# Registro de decisões · histórico integral

Texto de [DECISIONS](DECISIONS.md) até 24/12/2026, sem cortes. Não é fonte do estado atual.

## O que foi superado

| Antes | Superado ou ajustado por |
|---|---|
| D01, a parte "começar com script" | D11 (app com interface web local) |
| D02, revisões imutáveis | Exceção D19 (a gravação automática funde a sequência) |
| D04, experimento de motor | D12 (`rawpy` + `tone.py`) |
| D06 "aberta" no resultado do L01 | Fechada no resultado do lote F03–F04; na tabela, Aprovada |
| D11 e D15, "4 passos" | A tela tem 3 etapas desde a F26; nenhuma decisão registra a troca |
| D15, F09 congelada | D24 (F09 entra no L11) |
| D24, reconhecimento de pessoas no L11 | D34 (vai para a F42, em lote próprio) |
| D26, "o banco continua no esquema 11" | D40 (esquema 12), depois D45 (esquema 13) |
| "Ainda pendentes com a fotógrafa", amostra "antes de F05" | A F05 foi entregue; a amostra continua pendente |

## Texto anterior

19/12/2026 · diagnóstico inicial. Atualizar por nova entrada com evidência, impacto e condição de revisão.

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D01 | Requisito | Aplicativo independente, Windows e macOS. Começar com script | Mudança explícita de escopo |
| D02 | Proposta | Operar localmente, originais imutáveis e receitas versionadas fora da origem | Validar destino e retenção com a fotógrafa |
| D03 | Proposta | Base por luz e exceções individuais pela repetição observada em 5507–5509 | Se ensaios reservados favorecerem outro método |
| D04 | Experimento | Comparar RawTherapee CLI com darktable e rawpy | Escolher em F02 por qualidade, tempo e portabilidade |
| D05 | Proposta | Geometria revisável, P&B optativo, sem remoção automática de conteúdo | Só ampliar com amostras e autorização |
| D06 | Aprovada | App autônomo até a entrega final (JPEG sRGB padrão para pen drive e Banlek; Adobe RGB opcional). Sem continuidade obrigatória no Lightroom | Só rever se surgir exigência formal de continuar no RAW no Lightroom |

### Perguntas para o piloto

**Respondidas em 19/12/2026**
- Fluxo final: termina no aplicativo (D06 fechada). Entregas reais são pen drive com JPEG limpo (sem marca d'água) e venda individual no Banlek.
- Formatos e ingestão: foco inicial somente em Nikon NEF + JPG/MPO (D7000/D750), a partir de pasta já copiada do cartão no computador.
- Máquina real da fotógrafa: notebook Windows 11 Pro, Intel Core i7-9750H, 16 GB RAM, RTX 2060 (notebook), ~200 GB livres em SSD (ensaio ativo em edição) e ~500 GB livres em HD (arquivo após concluir), além de pen drive para entrega.
- Uso e perfil de usabilidade: uso exclusivo dela (sem distribuição comercial); usuária de 55 anos sem perfil técnico, habituada apenas a Lightroom e Photoshop — exige interface extremamente simples, passo a passo, sem terminal e sem jargão técnico.
- Metadados de entrega: remover GPS e histórico de edição, preservar data de captura (`DateTimeOriginal`) e permitir gravar Copyright / Creator (IPTC).

**Ainda pendentes com a fotógrafa**
- Ela fotografa sempre RAW+JPG ou só RAW?
- Adobe RGB nas finais analisadas foi intencional para laboratório ou padrão herdado do Lightroom?
- Disponibilizar amostra local real antes de F05: 30–50 NEFs D7000 (palco/ISO alto), 30–50 NEFs D750 (quadra/contraluz) e 1 bloco contínuo inédito de 150–300 NEFs seguidos com 2–3 mudanças de luz.
- Cronometrar o tempo ativo de um lote típico na rotina atual e confirmar quais ajustes ela nunca quer automáticos.

### Expansão de 19/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D07 | Proposta | Separar preset, modelo de trabalho e receita individual. [Experimento](pesquisa/comparativo.md) indica alta repetição de textura e baixa de exposição | Teste com uma referência por grupo em ensaios inéditos |
| D08 | Proposta | Priorizar fila recuperável e várias saídas antes de cosmética. Reduzir a necessidade de acompanhar o computador | Cronometrar o fluxo real e identificar onde se concentram as madrugadas |
| D09 | Proposta | Módulos declarativos locais, sem execução de código importado nem troca automática para nuvem | Revisar ao definir distribuição e formatos de extensão |
| D10 | Proposta | Pele, fundo e composição opcionais e reversíveis, fora da entrega automática inicial | Validar demanda e exemplos próprios por gênero |

### Resultado do L01 · 19/12/2026

- **D02** — aplicado ao inventário e à prova. As 47 fontes mantiveram os hashes, a escrita ocorre fora da origem e a galeria não precisa de rede. Retenção e descarte das cópias privadas continuam pendentes.
- **D04** — [comparação executada](features/F02.md). Usar rawpy 0.28.0 neutro como base técnica provisória pelo custo e pela reprodução no NEF disponível. Preservar RawTherapee 5.13 como alternativa de perfis e darktable 5.6.2 como comparador tonal. A proposta de quadra do rawpy escureceu os meios-tons. Reavaliar com aceite visual, NEFs D7000, outras condições de luz e PC alvo.
- **D06** — aberta. TIFF RGB16 é intermediário de laboratório e JPEG sRGB é prévia privada. Confirmar se o fluxo exige continuar no negativo no Lightroom antes de escolher a entrega. Não inferir equivalência de edição pelos arquivos renderizados.

### Resultado do lote F03–F04 · 19/12/2026

- **D03** — aplicado como estrutura. O [documento de grupos](features/F03.md) compartilha a base e mantém exposição por foto. 5507–5509 ficam no mesmo grupo. A proposta automática divide demais em palco e quadra, com 7 divisões extras e 1 fusão indevida contra os grupos analíticos não cegos. Rever limiares só com marcações cegas em ensaios inéditos.
- **D07** — a [receita individual](features/F04.md) existe e é versionada, mas a exposição estimada por cinza médio ficou mais longe das finais que um ganho fixo em 12 de 23 fotos. Não adotar a adaptação automática de exposição como padrão. Testar exposição ancorada em uma referência por grupo antes de qualquer aprendizado.
- **D06** — fechada após a conclusão técnica do lote F03–F04: o produto termina o fluxo até o JPEG final (pen drive limpo e Banlek), sem exigir retorno ao negativo no Lightroom.

### Decisões de produto, UX e custo × benefício · 19/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D11 | Aprovada | Interface web local enxuta (backend Python + HTML/CSS/JS puro em `127.0.0.1`), aberta por duplo clique no Windows 11 via Microsoft Edge em modo aplicativo (`msedge --app=...`). Sem React, Electron ou Qt. Fluxo linear em 4 passos, fonte legível, botões grandes com texto claro, vocabulário familiar do Lightroom e zero jargão técnico | Se a UI web limitar desempenho interativo de máscaras/pincel na Onda 3 |
| D12 | Aprovada | Motor enxuto no MVP: manter `rawpy` + `fotolote/tone.py` com prévia proxy em meia resolução para F05–F06 e ancorar a exposição do grupo na foto de referência ajustada pela fotógrafa (superando a limitação do cinza médio vista em F04) | Reavaliar adaptador `RawTherapee CLI` em F06 só se os NEFs reais (D7000 + D750) exigirem mais qualidade de ruído/altas luzes |
| D13 | Aprovada | Entrega padrão em JPEG **sRGB com ICC incorporado** (seguro para pen drive, celulares e Banlek), mantendo Adobe RGB apenas como opção explícita de impressão. Remover GPS e histórico de edição, preservar data de captura e oferecer Copyright / Creator (IPTC) | Se um laboratório confirmar exigência obrigatória de Adobe RGB como padrão |
| D14 | Aprovada | Alvo real: Windows 11 Pro, i7-9750H, 16 GB RAM, RTX 2060 (notebook), 200 GB SSD + 500 GB HD + pen drive. Não acumular milhares de TIFFs 16-bit no SSD; usar escrita exclusiva compatível com FAT32/exFAT (sem depender de `os.link`); manter CPU como baseline e RTX 2060 apenas como aceleração opcional futura | Mudança de máquina da fotógrafa |
| D15 | Aprovada | Uso pessoal/interno (só dela) e rota mais curta até o app utilizável: `F05 → F06 → F08` (desacoplando F08 de F07), sem certificado pago de assinatura Windows nem infra comercial. Foco em Nikon NEF + JPG/MPO a partir de pasta já copiada. Congelar `F09`, `F15`, `F17`, `F18` e `F19` como `Hipótese`; absorver regras simples de cena/câmera em `F10` | Após uso real do MVP em ensaios completos no Windows 11 |
| D16 | Proposta | Incluir detector facial local leve em CPU (ex.: YuNet via OpenCV `FaceDetectorYN`, apenas caixa do rosto, sem identidade) para o alerta "Rosto escuro" em F05, com degradação segura quando não houver rosto ou o detector falhar | Conferir tamanho no pacote e tempo por foto no planejamento de F05 |
| D17 | Aprovada | Distribuir por instalador único para Windows, com código e instaladores em repositório público no GitHub e atualização automática pela última Release, sem credencial. A pessoa responsável aceitou o repositório público em 20/12/2026. A checagem de versão é a única chamada de rede do programa, autorizada pela pessoa responsável em 20/12/2026: pergunta só qual é a última versão, não envia foto nem dado e pode ser desligada. Sem certificado de assinatura e sem arquivo de licença no início. `docs/analise/` permanece no repositório. Detalhes na [F27](features/F27.md) | Se o programa passar a ter outros usuários, ou se surgir qualquer outra chamada de rede |
| D18 | Aprovada | Sem etapa de aprovação: a gravação leva toda foto legível que não foi deixada de fora. Decisão da pessoa responsável em 20/12/2026, depois do segundo teste real. Avisos passam a ser só orientação | Se a fotógrafa pedir conferência obrigatória antes de gravar |
| D19 | Aceita como exceção | A gravação automática funde ajustes seguidos da mesma foto e apaga as revisões intermediárias da sequência. A revisão anterior à sequência fica intacta. Exceção à regra de revisões imutáveis da D02 | Se o histórico completo de cada foto passar a ser necessário |

### Resultado parcial do L03 (F05) · 19/12/2026

- **D11 e D12** — aplicados na [F05](features/F05.md): interface web local em `127.0.0.1` com HTML/CSS/JS puro em 4 passos, vocabulário Lightroom sem jargão, prévia proxy em meia resolução (sRGB + ICC) e ajustes propagados a partir da foto de referência do grupo com exceções individuais preservadas e `Desfazer` atômico em SQLite v1.
- **D16** — interface `YuNetFaceDetector` (CPU, apenas caixa do rosto, com `Lock` e reuso de instância) implementada sem adicionar OpenCV às dependências congeladas; degrada de forma segura (`indisponivel`) quando `cv2` ou o modelo `.onnx` local não estão presentes. Avaliar inclusão do binário/modelo no empacotamento em F08 após medir em NEFs reais.

### Resultado parcial do L03 (F06) · 20/12/2026

- **D13** — aplicado na [F06](features/F06.md): JPEG sRGB com ICC v2 incorporado por padrão, Adobe RGB só por opção explícita, sem GPS nem histórico, com data de captura, assinatura e direitos autorais.
- **D14** — aplicado: exportação em fluxo direto do original, sem TIFF intermediário, e escrita exclusiva sem `os.link`. Falta a prova em pen drive FAT32/exFAT real e no notebook alvo.
- **D12** — mantido `rawpy` + `fotolote/tone.py`. A reavaliação do motor continua dependendo de NEFs reais D7000 e D750 e da avaliação visual da fotógrafa.

### Resultado do L04 · 20/12/2026

- **D07** — a exposição ancorada na referência do grupo foi implementada na [F21](features/F21.md) como modo padrão da tela ao aplicar ao grupo, com a cópia de valores como alternativa. Em cenas sintéticas a mesma cena converge para a referência. Sem detector de rosto a medida é central e, em contraluz, flash ou assunto pequeno, o programa corrige só em parte e manda a foto para a revisão. Manter como padrão depende da comparação com as finais reais.
- **D05** — geometria revisável aplicada na [F07](features/F07.md): giro e corte propostos, nunca aplicados sem ação da fotógrafa, lente desligada por falta de perfil inequívoco.
- **D08** — fila recuperável ([F12](features/F12.md)) e várias saídas em uma passagem ([F13](features/F13.md)) entregues antes de cosmética.
- **D11, D14 e D15** — lançador por duplo clique e pasta de dados por usuária na [F08](features/F08.md). Nada foi executado no Windows 11. Executável único ficou fora.

### Desempenho no Windows · F28 · 20/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D20 | Aprovada | Par NEF+JPG com mesmo nome, modelo e data de captura é uma foto só mesmo quando o número de série do corpo falta nos dois arquivos; o arquivo usado é o JPG. Decisão da pessoa responsável em 20/12/2026, depois de ver 318 pares abertos como 636 fotos | Se aparecerem duas câmeras do mesmo modelo, sem número de série, com o mesmo nome de arquivo e o mesmo segundo de captura |
| D-P1 | Aprovada | Paralelismo por threads, não processos: LibRaw, Pillow e numpy liberam o GIL e escalam como processos; criar processo custa 1,2–2 s no Windows | Se um passo novo segurar o GIL |
| D-P2 | Aprovada | Cada arquivo é lido uma vez ao abrir a pasta: SHA-256, cabeçalho e miniatura saem do mesmo conteúdo. Dois leitores de disco (HD não ganha com mais), até seis trabalhadores de CPU | Se a pasta vier de SSD ou rede e o disco deixar de ser o gargalo |
| D-P3 | Aprovada | NEF validado só pelo cabeçalho, sem desempacotar o sensor; JPG validado pela decodificação reduzida da miniatura | Se NEF truncado sem par aparecer em uso real |
| D-P4 | Aprovada | O arquivo não usado do par não é lido nem tem SHA-256 na abertura (fica vazio) | Se o NEF passar a ser o arquivo preferido ou usado em alguma etapa |
| D-P5 | Aceita com limite | Prévia e miniatura lembram o SHA-256 conferido por caminho, tamanho e data. Um original trocado por outro de mesmo tamanho e mesma data passa na prévia; a gravação confere o SHA-256 completo | Se a recusa imediata na tela for exigida para qualquer troca |
| D-P6 | Aprovada | Miniatura linear com redução proporcional do JPEG, linearização por tabela e redução antes de linearizar. Diferença numérica pequena (até ~0,01 EV) aceita porque as medidas e propostas ficaram dentro das tolerâncias | Se a comparação visual com as finais reais apontar diferença |

### Biblioteca e salvamento · L08 · 21/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D21 | Aprovada com o lote | A biblioteca fica no banco existente e o horário de "Salvo" é gravado por gatilho na transação da decisão | Se os gatilhos pesarem em ensaios reais grandes |
| D22 | Aprovada com o lote | O programa abre na lista de ensaios, sem ler as fotos do último | Se ela preferir cair direto no último ensaio |
| D23 | Aceita com limite | Ao reabrir, foto com mesmo tamanho e mesma data não é lida de novo, no limite de D-P5 | Se for exigida recusa imediata de qualquer troca |
| D25 | Aprovada com o lote | Trabalho longo que cria algo nasce oculto ou com nome temporário e só aparece quando está inteiro e conferido (restauração, cópia dos ajustes) | Se surgir comando para apagar ensaios, limpar também as linhas ocultas |

### Qualidade e acabamento · L09 · 22/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D26 | Aprovada com o lote | O Detalhe manual mora num bloco opcional da receita. Sem ele, os pixels são os de antes; o banco continua no esquema 11 e a versão do motor não muda, para não marcar entregas prontas como vencidas | Se o cálculo automático mudar |
| D27 | Aceita com limite | O Detalhe só é mostrado em tamanho real; prévias reduzidas o ignoram e a tela diz isso. Um programa anterior aberto no mesmo banco também o ignora | Se ela julgar textura pela foto inteira |
| D28 | Aprovada com o lote | A divisão automática de grupos não muda. Juntar grupos parecidos é um pedido dela, com prévia e um Desfazer, e nunca divide | Com ensaios reservados e luzes marcadas pela fotógrafa |
| D29 | Aceita com limite | O programa reconhece uma divisão feita à mão por ela começar onde ele não dividiria. Evitou migrar o banco e serve também para ensaio restaurado. Dividir à mão no mesmo ponto em que o programa dividiria não é reconhecido | Se ela refizer a mesma separação mais de uma vez |
| D30 | Provisória | Grupos recolhíveis, abertos por padrão, antes da comparação dos [dois esboços](esbocos/) com a fotógrafa | Na comparação com a fotógrafa |

### QA de estilo e prova cega · L10 · 22/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D31 | Aprovada com o lote | O QA identifica o motor pelo hash do código que decide o resultado, não pela versão do programa | Se o motor passar a ter versão própria |
| D32 | Aprovada com o lote | Relatórios agregados do QA não são gravados; só medidas por ensaio. Revogar o ensaio basta para ele sair das conclusões | Se o cálculo pesar |
| D33 | Aprovada com o lote | Reserva aberta em uma prova não serve para outra, e ensaio revogado depois do encerramento impede promover receita | Só com novo desenho de prova |

### Aprendizado e reconhecimento de pessoas · 21/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D24 | Aprovada | A [F09](features/F09.md) deixa de ser hipótese (revê a D15) e entra no L11. Decisão da pessoa responsável: aprende com todas as fotos e correções feitas no programa, reconhece pessoas e não tem tela para apagar os dados nem voltar ao perfil anterior. É a autorização específica de uso para aprendizado pedida pelas regras do projeto, só local e só para a F09. Não autoriza envio nem inicia a implementação | No plano do L11: uso do reconhecimento, dados de rosto dos clientes e licença do modelo |
| D34 | Aprovada | Decisão da pessoa responsável em 22/12/2026: o L11 faz só o aprendizado de estilo ([F09](features/F09.md)). O reconhecimento de pessoas vai para a [F42](features/F42.md), em lote próprio. As demais regras da D24 continuam | Ao planejar a F42 |

### Aprendizado de estilo · L11 · 22/12/2026

Decisões tomadas durante a execução autônoma, para a pessoa responsável rever.

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D35 | Aprovada com o lote | O modelo é a combinação em camadas com porta de apoio, escolhida por experimento. Aprende mais devagar que vizinhos simples com poucos ensaios, em troca de mudar menos o que não conhece | Se com fotos reais a melhora demorar |
| D36 | Aceita com limite | Cena externa ou de luz suave nunca vista, com gosto oposto, ainda pode piorar. Fechar mais a porta custaria quase toda a melhora no estilo comum | Com exemplos reais dessas cenas |
| D37 | Aprovada com o lote | Aprende-se contra a edição que ela viu, não contra o que o motor de hoje faria. Exemplo sem essa edição é descartado | Só se o motor passar a ter versão própria |
| D38 | Aprovada com o lote | A oferta no ensaio aberto não muda foto aberta, ajustada, copiada, com modelo, deixada de fora ou já gravada, e exige concordância além do acaso. O botão “Refazer a edição automática” continua como antes | Se ela pedir a oferta mais cedo |
| D39 | Aprovada com o lote | `learning.py` fica fora da assinatura de `photoqa/engine.py`: o QA mede o automático puro, que o aprendizado não altera. O motor do aprendizado é identificado pelo comportamento, o que funciona no executável | Se o QA passar a medir a proposta personalizada |
| D40 | Aprovada com o lote | O banco vai para o esquema 12 com tabelas próprias. O aprendizado em segundo plano nunca cria nem migra o banco | — |

### Pares reais · L12 · 22/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D41 | Aceita com limite | O contraluz deixa de ter alvo mais claro e sombra extra ([L12](agentic/lotes/L12.md)). A escolha se repetiu deixando cada um dos 11 ensaios de fora, mas a primeira versão reprovou na conferência e não sobrou conjunto intocado | Com ensaios novos de contraluz ou se ela achar o assunto escuro |
| D42 | Aprovada com o lote | Calor, Pretos e sombras gerais não mudam no automático: o que ela faz varia entre ensaios. Fica para o aprendizado da [F09](features/F09.md), com a prova dele | Com mais ensaios do mesmo tipo |

### Organização do roadmap · 24/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D43 | Aprovada | Decisão da pessoa responsável em 24/12/2026: o próximo lote, [L13](agentic/lotes/L13.md), reúne as melhorias, o desempenho e as correções da [pesquisa](pesquisa/oportunidades-2026-12.md), e os lotes seguintes são ordenados pelo resultado, não pela facilidade. O reconhecimento de pessoas (F42) passa para o L23. Não autoriza desenvolver | Ao fim de cada lote |
| D44 | Proposta | [Ordem de L14 a L24](roadmap.md), por ganho estimado. As estimativas não foram medidas; as condições que mudam a ordem estão escritas no roadmap | Quando um ensaio dela for cronometrado por etapa |

### Execução do L13 · 25/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D45 | Aprovada com o lote | Banco no esquema 13 (`entry_notices`), único do L13. A F48 guarda os avisos da entrada. Migração com cópia conferida, sem mudar linha existente | — |
| D46 | Aprovada com o lote | A versão da revelação do NEF é separada da do JPG: mudar uma não devolve a outra a "a gravar". NEF já entregue pode voltar a "a gravar"; JPG não muda (decisão 3 do L13) | Ao trocar o motor do NEF (F71) |
| D47 | Aprovada com o lote | Parecidas: sem diferença clara, sem sugestão; confirmar vale como escolha dela. Sugerir a foto errada custa mais que calar. Em sintéticas parcialmente borradas, 235 erros viraram nenhum e 321 casos de 432 ficaram calados | Com as 50 rajadas reais dela |
| D48 | Aceita com limite | Miniaturas ficam em precisão inteira; a meia precisão reprovou. Mudou 18 de 3000 propostas, até 0,5 EV. A meta de memória da F47 não foi atingida e depende do dono | Quando se souber a memória do notebook dela |
| D49 | Tomada na execução | Arquivo vazio na entrega só é retirado com identidade confirmada; na dúvida, avisa o nome. Nunca apagar arquivo alheio vale mais que limpar sozinho | Depois do teste em pen drive e no Banlek |
| D50 | Tomada na execução | Gravação pausada de uma passada anterior só informa: não entra em Continuar nem trava a nova. A revisão mostrou a pausa antiga impedindo a gravação atual e gravando em destino que ela não pediu | Se ela sentir falta de retomar a antiga com um clique |
| D51 | Tomada na execução | Parecidas são preparadas com uma leitura por vez. Pico de 1,3 GB contra 1,8 com duas; 300 fotos em 30,5 s contra 17 | Quando se souber a memória do notebook dela |

### Execução do L14 · 25/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D52 | Aprovada com o lote | X tira e avança; dois X seguidos tiram duas fotos, e Ctrl+Z volta à foto. Um estado "ainda não decidi" pediria migração e outra tela, sem mudar o que é gravado (I5) | Se ela tirar foto sem querer |
| D53 | Aprovada com o lote | Somar inclui "Só esta foto", sem mudar a marca: quase toda foto ajustada à mão tem essa marca, e deixá-las de fora pularia justo as que ela mexeu. Somar mantém o ajuste próprio | Se ela estranhar |
| D54 | Aprovada com o lote | Limites da F53 escritos antes da medida e arbitrários. O "remendo" entrou na execução, ainda sem dado real, porque R não enxergava retoque pequeno | Depois da medida real |

### Execução do L15 · 25/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D55 | Aprovada com o lote | Os 130 pares estão só no computador Windows. Sem a medida, mudar o automático seria palpite: em sintéticas, levar a correção mediana às outras fotos ajudou só com hábito único. O lote saiu com ações pedidas por ela | Depois da medida da F53 |
| D56 | Aprovada com o lote | Pôr os três controles no aprendizado pede formato novo e descarta o perfil dela. Junta com a F57, em um treino só | No próximo treino |
| D57 | Aprovada com o lote | Realces negativo no motor clareia os claros: os dois modelos faziam o contrário das finais dela e apagavam a proteção de estouro | Ao calibrar com fotos dela |
| D58 | Aprovada pelo dono em 25/12/2026 | O dono pediu para pular o L16, baixar a prioridade dele e seguir do L17 em diante. O lugar exato, depois do L21, foi escolha nossa | Se o tempo dela estiver em enviar e atender |

### Execução do L17 · 25/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D59 | Aprovada com o lote | O YuNet é MIT, mas a origem das fotos de treino não foi esclarecida; dependência nova pede um sim próprio. O clique resolve sem os dois e não erra de pessoa. A F60 espera a medida da F53 e autorização | Se o dono autorizar um detector |
| D60 | Aprovada pelo dono em 26/12/2026 | O dono pediu para deixar F64 e F65 mais para a frente e juntar o L19 ao que ficou do L18. O número L25 e o lugar, depois do L16, foram escolha nossa | Se ela não tiver segunda cópia do cartão |
| D61 | Aprovada pelo dono em 26/12/2026 | Clicar rosto por rosto não serve para 2 mil fotos. OpenCV é Apache 2.0 e o YuNet é MIT, mas foi treinado no WIDER Face, de uso não comercial. Serve ao programa gratuito | Antes de vender o programa (F72) |

### Execução do L18 · 26/12/2026

| ID | Estado | Decisão e motivo | Quando rever |
|---|---|---|---|
| D62 | Aprovada com o lote | Em sintéticas, pele escura em estúdio bem iluminado subiu 0,70 EV e houve salto de 0,65 entre fotos seguidas: dois casos da regra de descarte escrita antes | Com fotos reais de palco, contraluz e estúdio |
| D63 | Decisão da execução, a confirmar | A ficha pedia uma região única por rajada. Ela pegava o fundo entre os rostos e sugeria a foto de rosto borrado. Preferimos não sugerir a sugerir errado | Depois das 50 rajadas dela |
