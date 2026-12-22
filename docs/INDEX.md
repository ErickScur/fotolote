# Fila de entregas

Diagnóstico concluído em 19/12/2026. L01 autorizado em 19/12/2026. Este índice controla o estado. As fichas controlam escopo, testes e evidências. [Visão](VISION.md) · [Análise](analise/README.md) · [Arquitetura](arquitetura.md) · [Decisões](DECISIONS.md) · [QA](qa/protocolo.md).

| ID | Entrega | Depende de | Estado |
|---|---|---|---|
| [F01](features/F01.md) | Inventário seguro | — | Aceita |
| [F02](features/F02.md) | Revelação e comparação de motores | F01 | Aceita |
| [F03](features/F03.md) | Grupos e referências de luz | F02 | Aceita |
| [F04](features/F04.md) | Correção adaptativa de tom e cor | F03 | Aceita |
| [F05](features/F05.md) | Revisão e ajustes persistentes | F04 | Em validação |
| [F06](features/F06.md) | Exportação e retomada | F05 | Em validação |
| [F07](features/F07.md) | Lente, rotação e recorte assistidos | F05 | Em validação |
| [F08](features/F08.md) | Lote de 2 mil e distribuição | F06 | Em validação |
| [F09](features/F09.md) | Aprender o estilo com os ajustes dela | F08, F22, F40, F41 | Em validação |

## Extensões após o diagnóstico

[Ordem sugerida e exemplos](roadmap.md) · [Paleta do Bruxo](pesquisa/paleta-do-bruxo.md) · [Comparativo e experimento](pesquisa/comparativo.md)

| ID | Entrega | Depende de | Estado |
|---|---|---|---|
| [F10](features/F10.md) | Presets seletivos e modelos de trabalho | F05 | Em validação |
| [F11](features/F11.md) | Triagem assistida e rajadas | F03, F05 | Em validação |
| [F12](features/F12.md) | Fila sem supervisão e resumo de retorno | F06 | Em validação |
| [F13](features/F13.md) | Exportação para vários destinos | F06, F10 | Em validação |
| [F14](features/F14.md) | Máscaras adaptativas e pincel | F05, F07 | Proposta |
| [F15](features/F15.md) | Retoque natural opcional | F14 | Hipótese |
| [F16](features/F16.md) | Cor criativa e acabamento | F10, F14 | Proposta |
| [F17](features/F17.md) | Fundo de estúdio e correção localizada | F14 | Hipótese |
| [F18](features/F18.md) | Composições e acervo criativo | F14, F16 | Hipótese |
| [F19](features/F19.md) | Regras e módulos expansíveis | F10, F12 | Hipótese |
| [F20](features/F20.md) | Arquivo e restauração de sessões | F06, F10 | Em validação |
| [F21](features/F21.md) | Ajuste automático por foto | F05, F10 | Em validação |
| [F22](features/F22.md) | Primeira edição automática com a cara da fotógrafa | F04, F21 | Em validação |
| [F23](features/F23.md) | Bancada em uma tela e tira de fotos | F05, F11 | Em validação |
| [F24](features/F24.md) | Avisos que dizem o que fazer | F05, F23 | Em validação |
| [F25](features/F25.md) | Ensaio inteiro de uma vez: visão geral e edição em massa | F21, F23, F24 | Em validação |
| [F26](features/F26.md) | Simplificação depois do segundo teste real | F07, F10, F25 | Em validação |
| [F27](features/F27.md) | Instalador para Windows, repositório público e atualização automática | F08, F12, F20 | Em validação |
| [F28](features/F28.md) | Desempenho no Windows e andamento visível | F25, F27 | Em validação |

## Após o primeiro uso do MVP · 20/12/2026

O responsável confirmou que o MVP está aprovado e em uso pela fotógrafa. O registro é do produto em conjunto. Permanecem as evidências e pendências individuais anteriores. [Ordem dos próximos lotes](roadmap.md) · [Plano de execução e coleta](agentic/lotes/L06.md). Somente planejamento autorizado.

| ID | Entrega | Depende de | Estado |
|---|---|---|---|
| [F29](features/F29.md) | Calor do azul ao amarelo | F04, F05, F10, F21 | Em validação |
| [F30](features/F30.md) | Detalhe manual, nitidez e redução de ruído | F10, F22, F28 | Em validação |
| [F31](features/F31.md) | Grupos de luz menos fragmentados | F03, F21, F22, F25 | Em validação |
| [F32](features/F32.md) | Abrir pasta ou escolher fotos com prévia | F28 | Em validação |
| [F33](features/F33.md) | Biblioteca local e salvamento automático | F20, F32 | Aceita |
| [F34](features/F34.md) | Cópia dos ajustes, recuperação e espaço em disco | F20, F33 | Aceita |
| [F35](features/F35.md) | Retirar avisos fotográficos da edição | F24, F26, F28 | Em validação |
| [F36](features/F36.md) | Aplicar ajustes ou modelo ao ensaio inteiro | F10, F21, F25, F28, F32 | Em validação |
| [F37](features/F37.md) | Identidade visual, biblioteca e bancada | F29, F30, F31, F34, F35, F36 | Em validação |
| [F38](features/F38.md) | Recepção privada de pares antes/depois | F01 | Em validação |
| [F39](features/F39.md) | PhotoQA retomável em Claude Code, Codex e Antigravity | F38 | Em validação |
| [F40](features/F40.md) | Mapa de estilo por ensaio, luz e tipo de foto | F39 | Em validação |
| [F41](features/F41.md) | Prova cega de receitas por contexto | F10, F22, F40 | Em validação |
| [F42](features/F42.md) | Reconhecer a mesma pessoa | F09 | Proposta |

**Marcos anteriores** — F02 decide o motor base. **MVP rápido no Windows 11**: `F05 → F06 → F08` (UI simples em 4 passos, exportação Pen Drive/Banlek e ícone por duplo clique, sem esperar F07). **Onda 2**: `F10`, `F13`, `F12` e `F20`. **Sob demanda**: `F07`, `F11`, `F14`, `F16`. **Congeladas (`Hipótese`)**: `F15`, `F17`, `F18`, `F19`. A aprovação de cada marco depende da [avaliação](qa/protocolo.md). [L03](agentic/lotes/L03.md) entregou F05 e F06, ambas em validação. [L04](agentic/lotes/L04.md) entregou em 20/12/2026 F08, F10, F13, F12, F20, F07, F21 e F11, todas em validação, sem ficha pulada. O aceite humano é feito ao final com fotos reais e pode reabrir qualquer ficha. [L05](agentic/lotes/L05.md) respondeu em 20/12/2026 a dois testes reais com F22 a F26, todas em validação, e preparou a F27.
