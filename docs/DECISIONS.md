# Registro de decisões

19/12/2026 · diagnóstico inicial. Atualizar por nova entrada com evidência, impacto e condição de revisão.

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D01 | Requisito | Aplicativo independente, Windows e macOS. Começar com script | Mudança explícita de escopo |
| D02 | Proposta | Operar localmente, originais imutáveis e receitas versionadas fora da origem | Validar destino e retenção com a fotógrafa |
| D03 | Proposta | Base por luz e exceções individuais pela repetição observada em 5507–5509 | Se ensaios reservados favorecerem outro método |
| D04 | Experimento | Comparar RawTherapee CLI com darktable e rawpy | Escolher em F02 por qualidade, tempo e portabilidade |
| D05 | Proposta | Geometria revisável, P&B optativo, sem remoção automática de conteúdo | Só ampliar com amostras e autorização |
| D06 | Pendente | Formato de entrega e continuidade no Lightroom | Confirmar se precisa de RAW ajustável, TIFF intermediário ou JPEG final antes de fixar F02 |

## Perguntas para o piloto

- Ela fotografa sempre RAW+JPG? Consegue disponibilizar localmente NEFs e exportações das mesmas tomadas, em especial D7000 e contraluz?
- Qual Windows, processador, memória, espaço livre e destino habitual? Há disco externo ou pasta sincronizada?
- Quais decisões quer revisar sempre? Qual proporção usa para impressão? Adobe RGB é intencional para o laboratório?
- Quanto tempo ativo leva hoje um lote típico? Quanto aceita esperar pela primeira prévia e pelo lote completo?

## Expansão de 19/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D07 | Proposta | Separar preset, modelo de trabalho e receita individual. [Experimento](pesquisa/comparativo.md) indica alta repetição de textura e baixa de exposição | Teste com uma referência por grupo em ensaios inéditos |
| D08 | Proposta | Priorizar fila recuperável e várias saídas antes de cosmética. Reduzir a necessidade de acompanhar o computador | Cronometrar o fluxo real e identificar onde se concentram as madrugadas |
| D09 | Proposta | Módulos declarativos locais, sem execução de código importado nem troca automática para nuvem | Revisar ao definir distribuição e formatos de extensão |
| D10 | Proposta | Pele, fundo e composição opcionais e reversíveis, fora da entrega automática inicial | Validar demanda e exemplos próprios por gênero |

## Resultado do L01 · 19/12/2026

- **D02** — aplicado ao inventário e à prova. As 47 fontes mantiveram os hashes, a escrita ocorre fora da origem e a galeria não precisa de rede. Retenção e descarte das cópias privadas continuam pendentes.
- **D04** — [comparação executada](features/F02.md). Usar rawpy 0.28.0 neutro como base técnica provisória pelo custo e pela reprodução no NEF disponível. Preservar RawTherapee 5.13 como alternativa de perfis e darktable 5.6.2 como comparador tonal. A proposta de quadra do rawpy escureceu os meios-tons. Reavaliar com aceite visual, NEFs D7000, outras condições de luz e PC alvo.
- **D06** — aberta. TIFF RGB16 é intermediário de laboratório e JPEG sRGB é prévia privada. Confirmar se o fluxo exige continuar no negativo no Lightroom antes de escolher a entrega. Não inferir equivalência de edição pelos arquivos renderizados.
