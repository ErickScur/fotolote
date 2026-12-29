# Fila de entregas

Diagnóstico concluído em 19/12/2026. L01 autorizado em 19/12/2026. Este índice controla o estado. As fichas controlam escopo, testes e evidências. [Visão](VISION.md) · [Análise](analise/README.md) · [Arquitetura](arquitetura.md) · [Produto](produto.md) · [Decisões](DECISIONS.md) · [Pendências](pendencias.md) · [QA](qa/protocolo.md).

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

## Roadmap de 24/12/2026

Fichas criadas a partir da [pesquisa](pesquisa/oportunidades-2026-12.md). O [L13](agentic/lotes/L13.md) fechou em 25/12/2026: F43 a F46, F48 a F50 e F75 em validação; a F47 segue em execução, à espera da decisão sobre memória. O [L14](agentic/lotes/L14.md) fechou no mesmo dia: F51 e F52 em validação; a F53 segue em execução, com a leitura dos pares autorizada, à espera de rodar no computador Windows, onde eles estão. O [L15](agentic/lotes/L15.md) fechou em 25/12/2026 só com ações pedidas por ela: F54, F56 e F76 em validação; F55 e F57 esperam a medida da F53. As demais seguem a [ordem do roadmap](roadmap.md). O [L17](agentic/lotes/L17.md) fechou em 25/12/2026: F58 e F59 em validação, com clique dela no lugar do detector; a F60 saiu do lote e espera medida e autorização. O [L18](agentic/lotes/L18.md) fechou em 26/12/2026: F66, F68, F77 e F79 em validação; a F78 foi feita e retirada pela regra de descarte dela. O [L26](agentic/lotes/L26.md), só de desempenho no Windows, fechou em 27/12/2026: F80 a F86 em validação.

| ID | Entrega | Depende de | Estado |
|---|---|---|---|
| [F43](features/F43.md) | Base de medida e testes confiáveis | — | Em validação |
| [F44](features/F44.md) | Gravação mais rápida com os mesmos pixels | F43 | Em validação |
| [F45](features/F45.md) | Entrega sem arquivo vazio nem sobra escondida | F43, F44 | Em validação |
| [F46](features/F46.md) | Bancada que responde na hora | F43 | Em validação |
| [F47](features/F47.md) | Ensaio de 2 mil fotos sem susto | F43, F46 | Em execução |
| [F48](features/F48.md) | Entrada que avisa e não perde foto | F43, F44, F46 | Em validação |
| [F49](features/F49.md) | Parecidas com sugestão confiável | F11, F47, F48 | Em validação |
| [F50](features/F50.md) | Defeitos antigos anotados nas fichas | F45, F47, F48, F49 | Em validação |
| [F51](features/F51.md) | Escolher fotos só com o teclado | F11, F46, F49 | Em validação |
| [F52](features/F52.md) | Ajustar com menos gestos | F36, F46 | Em validação |
| [F53](features/F53.md) | Medir onde o automático erra | F39, F40, F43 | Em execução |
| [F54](features/F54.md) | Igualar a sequência foto a foto | F31 | Em validação |
| [F55](features/F55.md) | Acertar poucas fotos e o resto acompanhar | F09, F53 | Proposta |
| [F56](features/F56.md) | Contraste, matiz e vibração | F10 | Em validação |
| [F57](features/F57.md) | Estouro, pretos e sombras no automático | F22, F53 | Proposta |
| [F58](features/F58.md) | Luz certa pelo rosto | F22, F56 | Em validação |
| [F59](features/F59.md) | Conferir rostos sem dar zoom | F49 | Em validação |
| [F60](features/F60.md) | Aprender com entregas antigas | F09, F38 | Proposta |
| [F61](features/F61.md) | À venda na mesma noite | F13, F45 | Proposta |
| [F62](features/F62.md) | Pedidos, nomes e ficha do evento | F06, F13 | Proposta |
| [F63](features/F63.md) | Ida e volta ao Photoshop | F13, F45 | Proposta |
| [F64](features/F64.md) | Trazer do cartão com duas cópias | F32 | Proposta |
| [F65](features/F65.md) | Espaço, cópias e lista de ensaios | F20, F34 | Proposta |
| [F66](features/F66.md) | Relógio das duas câmeras | F03, F48 | Em validação |
| [F67](features/F67.md) | Resolução cheia quando o JPG é pequeno | F48 | Proposta |
| [F68](features/F68.md) | Cortar e endireitar rápido | F07, F26 | Em validação |
| [F69](features/F69.md) | Cortar sem decepar e corrigir a lente | F07, F53, F68, F77 | Proposta |
| [F70](features/F70.md) | ISO alto mais limpo | F30, F44 | Proposta |
| [F71](features/F71.md) | Cor fiel no NEF e na impressão | F06, F48 | Proposta |
| [F72](features/F72.md) | Distribuir dentro da lei | F27 | Proposta |
| [F73](features/F73.md) | Outras câmeras | F48, F72 | Proposta |
| [F74](features/F74.md) | Outras plataformas e fluxos | F13, F72 | Proposta |
| [F75](features/F75.md) | Tela em partes para trabalho em paralelo | — | Em validação |
| [F76](features/F76.md) | Modelos dela | F10, F09 | Em validação |
| [F77](features/F77.md) | Achar os rostos sozinho | F05, F44 | Em validação |
| [F78](features/F78.md) | Luz automática pelos rostos | F22, F58, F77 | Proposta |
| [F79](features/F79.md) | Comparar já no rosto | F59, F77 | Em validação |
| [F80](features/F80.md) | Régua de desempenho de ponta a ponta | F43 | Em validação |
| [F81](features/F81.md) | Cor e luz acompanham o dedo | F46, F80, F83 | Em validação |
| [F82](features/F82.md) | Zoom e 100% sem engasgo | F30, F46, F80, F83 | Em validação |
| [F83](features/F83.md) | Cálculo de imagem que usa o processador inteiro | F44, F80 | Em validação |
| [F84](features/F84.md) | Abrir, navegar e usar bem a memória | F46, F80 | Em validação |
| [F85](features/F85.md) | Janela e início ajustados ao Windows | F80 | Em validação |
| [F86](features/F86.md) | Gravar mais rápido, com os mesmos bytes | F44, F45, F80 | Em validação |

**Marcos anteriores (histórico; a ordem atual está no [roadmap](roadmap.md))** — F02 decide o motor base. **MVP rápido no Windows 11**: `F05 → F06 → F08` (UI simples em 4 passos, exportação Pen Drive/Banlek e ícone por duplo clique, sem esperar F07). **Onda 2**: `F10`, `F13`, `F12` e `F20`. **Sob demanda**: `F07`, `F11`, `F14`, `F16`. **Congeladas (`Hipótese`)**: `F15`, `F17`, `F18`, `F19`. A aprovação de cada marco depende da [avaliação](qa/protocolo.md). [L03](agentic/lotes/L03.md) entregou F05 e F06, ambas em validação. [L04](agentic/lotes/L04.md) entregou em 20/12/2026 F08, F10, F13, F12, F20, F07, F21 e F11, todas em validação, sem ficha pulada. O aceite humano é feito ao final com fotos reais e pode reabrir qualquer ficha. [L05](agentic/lotes/L05.md) respondeu em 20/12/2026 a dois testes reais com F22 a F26, todas em validação, e preparou a F27.
