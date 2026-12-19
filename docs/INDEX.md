# Fila de entregas

Diagnóstico concluído em 19/12/2026. L01 autorizado em 19/12/2026. Este índice controla o estado. As fichas controlam escopo, testes e evidências. [Visão](VISION.md) · [Análise](analise/README.md) · [Arquitetura](arquitetura.md) · [Decisões](DECISIONS.md) · [QA](qa/protocolo.md).

| ID | Entrega | Depende de | Estado |
|---|---|---|---|
| [F01](features/F01.md) | Inventário seguro | — | Em validação |
| [F02](features/F02.md) | Revelação e comparação de motores | F01 | Em validação |
| [F03](features/F03.md) | Grupos e referências de luz | F02 | Proposta |
| [F04](features/F04.md) | Correção adaptativa de tom e cor | F03 | Proposta |
| [F05](features/F05.md) | Revisão e ajustes persistentes | F04 | Proposta |
| [F06](features/F06.md) | Exportação e retomada | F05 | Proposta |
| [F07](features/F07.md) | Lente, rotação e recorte assistidos | F05 | Proposta |
| [F08](features/F08.md) | Lote de 2 mil e distribuição | F06, F07 | Proposta |
| [F09](features/F09.md) | Personalização aprendida | F08 e dados consentidos | Hipótese |

## Extensões após o diagnóstico

[Ordem sugerida e exemplos](roadmap.md) · [Paleta do Bruxo](pesquisa/paleta-do-bruxo.md) · [Comparativo e experimento](pesquisa/comparativo.md)

| ID | Entrega | Depende de | Estado |
|---|---|---|---|
| [F10](features/F10.md) | Presets seletivos e modelos de trabalho | F05 | Proposta |
| [F11](features/F11.md) | Triagem assistida e rajadas | F03, F05 | Proposta |
| [F12](features/F12.md) | Fila sem supervisão e resumo de retorno | F06 | Proposta |
| [F13](features/F13.md) | Exportação para vários destinos | F06, F10 | Proposta |
| [F14](features/F14.md) | Máscaras adaptativas e pincel | F05, F07 | Proposta |
| [F15](features/F15.md) | Retoque natural opcional | F14 | Proposta |
| [F16](features/F16.md) | Cor criativa e acabamento | F10, F14 | Proposta |
| [F17](features/F17.md) | Fundo de estúdio e correção localizada | F14 | Proposta |
| [F18](features/F18.md) | Composições e acervo criativo | F14, F16 | Proposta |
| [F19](features/F19.md) | Regras e módulos expansíveis | F10, F12 | Proposta |
| [F20](features/F20.md) | Arquivo e restauração de sessões | F06, F10 | Proposta |

**Marcos** — F02 decide o motor. F06 permite piloto tonal em lote pequeno. F07 inclui geometria com revisão. F08 decide uso recorrente no Windows. F09 é opcional. A aprovação de cada marco depende da [avaliação](qa/protocolo.md).
