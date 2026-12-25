# Arquitetura proposta e pesquisa (histórico)

> **Histórico.** Texto anterior de `docs/arquitetura.md`, copiado em 25/12/2026 sem mudança além dos links. Mistura pesquisa, propostas e relatos por lote; várias afirmações foram superadas (versões de esquema, 4 passos, aprovação, limites do Desfazer). Para o código de hoje, leia o [mapa de arquitetura](../arquitetura.md); para decisões vivas, [DECISIONS](../DECISIONS.md).

## Experimento de motor

Começar com Python para coordenar arquivos, SQLite local e um adaptador para o revelador. A interface recebe uma receita independente do fornecedor. O motor pode mudar sem invalidar a seleção humana. O núcleo funciona sem rede ou GPU. No diagnóstico, o levantamento exercitou leitura via Pillow e rawpy e medições OpenCV no macOS. A [prova L01](../features/F02.md) depois comparou os três reveladores.

| Candidato | Papel e justificativa | Prova antes de adotar |
|---|---|---|
| [RawTherapee CLI](https://rawpedia.pixls.us/command-line_options/) | Primeira opção. Sobrepõe perfis PP3 por ordem com -p. Adequado para base de câmera, cena e exceção. Permite saída TIFF de 16 bits | Fixar versão e perfil completo, isolar configurações do usuário, testar inicialização por arquivo, suporte ao NEF e reprodução entre sistemas |
| [darktable-cli](https://docs.darktable.org/usermanual/development/en/special-topics/program-invocation/darktable-cli/) | Comparador para RAW, histórico XMP próprio e estilos | Isolar configuração, medir custo, variação de padrões e fidelidade. XMP Adobe não garante equivalência |
| [rawpy/LibRaw](https://github.com/letmaik/rawpy) | Extração de prévia e controle neutro do experimento com WB da câmera. Permite inspecionar o sensor | Uma solução própria exigiria manter curvas, gestão de cor, ruído e nitidez. Não assumir que a prévia mostra recuperação disponível |
| [Lensfun](https://lensfun.github.io/) | Perfis ópticos quando houver correspondência inequívoca, preferencialmente dentro do revelador | Verificar modelo real, focal e versão da base. Testar distorção, vinheta e aberração separadas. Desligado se ambíguo |
| [Pillow ImageCms](https://pillow.readthedocs.io/en/stable/reference/ImageCms.html) e [OpenCV](https://docs.opencv.org/4.x/d1/de0/tutorial_py_feature_homography.html) | Orientação, conversão ICC e análise de prévias, pontos e linhas | Verificar MPO, imagens verticais, ICC ausente, fontes corrompidas e memória. Não quantizar o caminho RAW completo em 8 bits |

Para F02, revelar o mesmo arquivo com motor neutro, perfil fixo e proposta de cena. Gerar prévias no mesmo espaço, também comparar ampliações de rosto, tecido escuro e realces. Registrar receita, versão, perfil, tempo frio/quente e pico de RAM. Eliminar um motor se ele escrever junto à fonte ou variar silenciosamente com preferências globais. Comparar com a pronta sem usá-la como entrada. Reservar o teste cego para novos ensaios. Instalação separada no protótipo. Antes de empacotar, conferir licenças dos binários, modelos, perfis e bases, avisos e obrigações de redistribuição.

### Implementado no L01 · 19/12/2026

O núcleo `fotolote` grava [manifesto v1](../features/F01.md) com hash e caminho relativo. O experimento valida os três pares da amostra, usa cópias e invoca um motor de cada vez com prazo, diretórios e preferências separados. O worker rawpy recebe a receita sem acesso programático à referência. O processo de comparação normaliza as prévias e monta HTML estático. A seleção provisória é rawpy neutro. O destino privado novo evita reusar saídas parciais. O relatório e a galeria só são gerados depois das verificações. SQLite para sessões do editor, fila recuperável, aplicação de ajustes em lote e distribuição permanecem propostas.

### Implementado no lote F03–F04 · 19/12/2026

`fotolote.features` mede uma miniatura linear por fonte. `fotolote.groups` ordena por câmera e horário, propõe [grupos de luz](../features/F03.md), aceita divisão e união humanas em revisões novas e pontua a proposta contra marcações. `fotolote.tone` calcula e aplica a [receita v1](../features/F04.md) em RGB linear sem depender de E/S. `fotolote.develop` gera prévias neutra, fixa e adaptativa, receitas, relatório e galeria. Tudo em JSON e JPEG privados em `local/`. A execução da receita é própria, em numpy, e vale para prévia. RawTherapee e darktable não recebem receita. A proposta adaptativa não superou o ganho fixo na amostra. SQLite, aprovação, exportação e fila continuam propostas.

### Implementado em F05 · 19/12/2026

`fotolote.tone` ganhou controles opcionais retrocompatíveis (`whites`, `blacks`, `temperature`, `bw`). `fotolote.alerts` implementa os 5 alertas nominais, detector facial CPU plugável (`YuNetFaceDetector`, com degradação limpa sem OpenCV/modelo local) e amostra aleatória de 10% (mínimo 5 por grupo). `fotolote.preview` gera e limita em disco prévias proxy em meia resolução (sRGB com ICC incorporado, abertura única de NEF em `half_size=True`). `fotolote.session` persiste sessões em SQLite versionado (`PRAGMA user_version = 1`) com revisões imutáveis, exceções preservadas, `Desfazer` atômico, união/divisão inclusive entre câmeras e tempo ativo local. `fotolote.web` e `fotolote/static/` servem a interface local em 4 passos exclusivamente em `127.0.0.1` com token de sessão, prévia rascunho sem mutar o banco e vocabulário Lightroom sem jargão. Exportação definitiva (F06) e lançador/escala Windows 11 (F08) permanecem pendentes.

A [inicialização local](../../README.md#abrir-a-revisão-local) usa um banco por caminho informado e recupera a sessão mais recente. O navegador envia a revisão da receita ao buscar a prévia e ao registrar a decisão. Se outra aba mudar a receita, o servidor responde com conflito (409) e a usuária deve recarregar a página. O rascunho só vira uma revisão ao aplicar os ajustes.

Por padrão, o lado maior da prévia tem até 1024 px. O cache usa 200 MiB e preserva a última prévia solicitada mesmo se ela sozinha exceder o orçamento. A limpeza considera apenas nomes reservados no formato `fotolote-<32 dígitos hexadecimais minúsculos>.jpg`. Prévias antigas sem prefixo ficam fora da limpeza automática para proteger JPEGs preexistentes.

### Implementado em F06 · 20/12/2026

`fotolote.export` grava as [versões finais](../features/F06.md) direto do original, uma foto por vez, sem TIFF intermediário. Os perfis são `pen_drive` e `banlek`. O padrão é sRGB com ICC v2 incorporado e Adobe RGB só por opção explícita. Os metadados são reconstruídos do zero: data de captura, assinatura e direitos autorais (EXIF em ASCII e IPTC em UTF-8), sem GPS, XMP ou dados da câmera.

A escrita não usa `os.link`. O temporário de nome reservado é criado com `O_CREAT | O_EXCL` no destino, sincronizado, reaberto e validado com `photoqa` (ou verificação equivalente acima de 25 MP). O nome final é reservado com criação exclusiva e a identidade dessa reserva (dispositivo, inode e horário) fica no banco. A promoção só acontece se a reserva continuar vazia e com a mesma identidade. Arquivo alheio nunca é sobrescrito e vira falha daquela foto.

O SQLite passou ao esquema v2 (`export_jobs`, `export_items`, `export_leases`). A migração v1 → v2 guarda uma cópia de segurança conferida antes de alterar o banco. Só entram fotos aprovadas na revisão atual da receita, conferida de novo antes de renderizar e antes de promover. A chave de retomada reúne hash da fonte, revisão, motor, perfil, espaço de cor e textos. Reexecução idêntica confere tamanho e hash e não recomprime. Disco cheio e destino indisponível pausam a fila. Uma concessão por sessão no banco, renovada por batimento, impede duas exportações simultâneas, inclusive entre a linha de comando e a interface.

`fotolote.web` ganhou o `ExportManager` (uma thread por sessão) e as rotas de estimativa, início, situação, pausa, continuação e cancelamento. O Passo 4 da interface usa essas rotas. Lançador e escala (F08) e geometria (F07) permanecem pendentes.

### Implementado em F08 · 20/12/2026

`fotolote.launcher` resolve a pasta de dados por usuária (`FOTOLOTE_HOME`, `%LOCALAPPDATA%\\Fotolote` ou `~/Library/Application Support/Fotolote`), garante instância única por arquivo de trava, abre o Edge em modo aplicativo no Windows ou o navegador padrão e encerra o servidor quando a janela fecha ou pelo botão da tela. [Detalhes e pendências](../features/F08.md). `fotolote.session` migra por cadeia de passos (`MIGRATIONS`) com uma cópia conferida e recusa banco mais novo. O Desfazer de aprovação guarda só a foto afetada e o histórico mantém 100 passos. `fotolote.folderpicker` abre o diálogo nativo sem shell. `fotolote.applog` e `fotolote.diagnostics` geram registro e pacote sem dados privados. `fotolote.loadtest` mede carga sintética. Nada disso foi executado no Windows.

### Implementado em F10 · 20/12/2026

`fotolote.presets` resolve um [modelo pronto](../features/F10.md) sobre a base da foto com as operações manter, definir, somar e adaptar e uma intensidade. A base fica registrada em `preset_applications` (esquema v3), então reaplicar não acumula. A aplicação por foto, grupo ou ensaio é uma transação com um passo de Desfazer e respeita as exceções individuais. Arquivos de modelo importados são dados validados, sem código, caminho ou endereço.

### Implementado em F13 · 20/12/2026

`export.run_export_multi` grava [até quatro destinos em uma passagem](../features/F13.md): cada foto é revelada uma vez e codificada por destino, e cada destino continua sendo um trabalho próprio com as garantias da F06. Os trabalhos de uma passagem compartilham `batch_id`. Falha de um destino pausa só ele. Os perfis são `pen_drive`, `banlek`, `prova` (marca de texto, 1.600 px) e `impressao`. Pastas iguais ou aninhadas e prova junto de entrega limpa são recusadas antes de qualquer escrita.

### Implementado em F12 · 20/12/2026

`fotolote.queue` guarda a [fila de gravação](../features/F12.md) no banco (esquema v4) com conexão própria e roda um ensaio por vez em uma thread, sempre pela exportação existente. Cada falha fica restrita ao ensaio afetado. `fotolote.power` impede a suspensão só enquanto a fila roda e libera em todos os finais. O resumo de retorno calcula estados exclusivos por foto e pendências com a ação a tomar.

### Implementado em F20 · 20/12/2026

`fotolote.archive` [religa uma pasta movida](../features/F20.md) conferindo o conteúdo de cada arquivo em segundo plano e trocando a pasta e os caminhos relativos em uma transação, sem tocar em receitas nem aprovações. Também grava a cópia das decisões em JSON sem caminhos absolutos e a restaura em um ensaio novo por conteúdo. `ProxyCache.clear` remove só prévias de nome reservado. O estado do ensaio informa se a pasta das fotos está acessível.

### Implementado em F07 · 20/12/2026

`fotolote.geometry` estima a inclinação pelo consenso de linhas e aplica [giro e corte](../features/F07.md) na imagem linear antes do tom, sempre dentro do maior retângulo sem borda vazia. A receita ganha a chave opcional `geometry`, por foto. Sem ela o resultado é idêntico ao anterior. As propostas ficam guardadas (esquema v5) e nada é aplicado sem ação da fotógrafa. Lente desligada.

### Implementado em F21 · 20/12/2026

`fotolote.autoadjust` mede o nível de luz do assunto (rosto com o detector opcional, senão mediana central) e resolve, [foto a foto](../features/F21.md), a exposição que a iguala à referência ajustada, dentro de 1,5 EV e com proteção de realces. A temperatura aproxima metade da diferença. O cálculo parte da foto original, então não acumula. Cena não comparável recebe metade da correção e o aviso Luz diferente da referência. O modo copiar continua disponível e idêntico.

### Implementado em F11 · 20/12/2026

`fotolote.stacks` agrupa [fotos parecidas](../features/F11.md) consecutivas do mesmo grupo e câmera, com até 3 segundos de intervalo e miniaturas semelhantes, e sugere uma por nitidez e luz, com o motivo em palavras. As pilhas ficam em tabelas próprias (esquema v7) e não entram em aprovação, receita nem exportação. O cálculo roda em segundo plano, fora do bloqueio do ensaio.

### Implementado no L09 · 22/12/2026

`fotolote.detail` calcula [nitidez e redução de ruído](../features/F30.md) manuais por família, em faixas com sobreposição, e só roda quando a receita tem o bloco `detail`. O recorte a 100% sai da mesma revelação da gravação. `groups.join_similar` propõe [uniões entre grupos existentes](../features/F31.md) sem mudar `propose`. `fotolote.regroup` mede em segundo plano, guarda a prévia só na memória e aplica numa transação, com um passo de Desfazer. O banco continua no esquema v11.

A [biblioteca](../features/F33.md) é uma linha por ensaio no mesmo SQLite (esquema v11). Gatilhos registram a última decisão gravada dentro da própria transação. A lista não abre sessões nem lê fotos.

### Arquitetura do MVP desktop (F05–F08) · 19/12/2026

Decisões [D06 e D11–D16](../DECISIONS.md) otimizadas para entrega rápida, uso pessoal no notebook Windows 11 Pro (i7-9750H, 16 GB RAM, RTX 2060, 200 GB SSD + 500 GB HD + pen drive) e máxima simplicidade de uso (usuária de 55 anos habituada a Lightroom/Photoshop):

- **Interface web local enxuta (sem Electron, React ou Qt)** — servidor HTTP local em Python vinculado apenas a `127.0.0.1` com token de sessão local e frontend HTML/CSS/JS puro, sem etapa de build JS. No Windows 11, um lançador por duplo clique abre o Microsoft Edge nativo em modo aplicativo (`msedge --app=http://127.0.0.1:PORTA`), apresentando janela limpa sem barra de endereço ou abas. No macOS abre no navegador padrão ou modo app local.
- **Prévias proxy e orçamento de disco no SSD de 200 GB** — a UI interativa em F05 opera sobre prévias em meia resolução (sRGB com ICC incorporado, em cache local com teto configurável de disco) para que os ajustes de luz e cor respondam rapidamente. A exportação final em F06 renderiza em streaming direto do original para JPEG sRGB (ou Adobe RGB quando escolhido), sem gravar milhares de TIFFs 16-bit intermediários no SSD.
- **Exposição ancorada em referência e motor enxuto** — como F04 mostrou que o alvo automático de cinza médio não supera ganho fixo, F05 ancora o grupo na foto de referência ajustada pela fotógrafa (controles no vocabulário do Lightroom: Exposição, Realces, Sombras, Brancos, Pretos, Temperatura e P&B) e propaga a base preservando exceções individuais. `rawpy` + `fotolote/tone.py` permanece como motor do MVP; `RawTherapee CLI` fica reservado para reavaliação em F06 apenas se os NEFs reais (D7000 + D750) exigirem mais qualidade de ruído ou recuperação de altas luzes.
- **Escrita segura sem depender de hard links** — `write_exclusive` em F01 usa `os.link`, que falha em volumes **FAT32/exFAT** (pen drives e HDs externos). Em F06 e F08, a escrita exclusiva/atômica deve suportar FAT32/exFAT (`O_CREAT | O_EXCL` em arquivo temporário no destino ou promoção controlada sem sobrescrever arquivos existentes) mantendo garantia de integridade antes de confirmar.
- **SQLite versionado e detector facial leve** — sessões, grupos, revisões de receita, aprovações, exceções, métricas locais de tempo ativo e fila de exportação ficam em SQLite local com migração de schema por versão. Para o alerta "Rosto escuro" em F05, usar detector facial local leve em CPU (ex.: YuNet via OpenCV `FaceDetectorYN`, apenas caixa de detecção, sem identidade ou embeddings persistidos), com fallback limpo se indisponível. CPU é o baseline obrigatório; a RTX 2060 do notebook fica apenas como aceleração opcional futura.

## Como calcular uma proposta

1. Catalogar por sessão e caminho relativo, com impressão do conteúdo. Manter data e câmera para ordenação. Numeração isolada não é identidade. Verificar mudança de relógio entre câmeras. Separar pastas de referência, cache e exportação.
2. Com prévias pequenas orientadas e geridas por ICC, extrair quantis de luminosidade global e por região, áreas saturadas por canal, distribuição de cor, contraste, ISO e compensação da câmera. Em RAW, validar extremos contra a revelação de baixa resolução do próprio motor.
3. Propor fronteiras por saltos de tempo, câmera, distância entre histogramas e mudança de iluminação sustentada. Explorar janelas vizinhas para distinguir flash isolado de troca de ambiente. Escolher a foto mais próxima do centro do grupo e seus extremos. Sem tempo confiável, agrupar com menor confiança e oferecer revisão.
4. Começar com WB de captura. Aplicar correção de grupo confirmada, regularizar diferenças entre vizinhas de luz semelhante e preservar uma dominante intencional de palco. Estimar exposição pelo desvio em relação à referência aprovada em luz linear, com limites calibrados. Simular pequenos passos no motor real. Penalizar perda de detalhe nos canais claros, sombras ruidosas e saltos na sequência. Em contraluz testar curva de sombras antes de elevar ainda mais a exposição.
5. Usar regiões de interesse manuais no piloto. Avaliar detector local de pessoas sem identificação apenas contra essa base. Se faltar região confiável, houver múltiplos sujeitos em luz conflitante ou ganho extremo, enviar à revisão. Não assumir um mesmo brilho ou cor de pele para todos. Ajustar ruído por câmera e ISO, avaliar nitidez em escala real.
6. Aplicar orientação uma vez. Se habilitada, corrigir lente antes de estimar linhas e perspectiva. Propor rotação só com consenso de linhas estruturais, descontando redes e diagonais. Recalcular o maior quadro sem bordas vazias. Proteger grupos, membros e equipamentos esportivos. Guardar coordenadas normalizadas e transformação inversa. Reenquadramento expressivo exige confirmação.
7. Renderizar do original com ordem nativa documentada do motor. Prévia sRGB identificada. Oferecer exportação sRGB ou Adobe RGB com ICC e intenção confirmada. Reduzir metadados pessoais por padrão. Não transportar o histórico de edição para o JPEG público.

## Contrato e recuperação

- Sessão local com tabelas de fontes, grupos, versões de receita, avaliações e tarefas. Receita imutável guarda esquema, hash da fonte, base e revisão do grupo, exceções individuais, motor e versão, perfil, ajustes, transformações, motivos de revisão e autoria humana ou automática.
- Estados de processamento descoberto → analisado → proposto → renderizado → verificado, com erro recuperável por etapa. Aprovação humana é independente e vinculada à versão. Mudar uma base preserva ajustes individuais e invalida aprovações afetadas. Retomar apenas saídas verificadas com chave fonte + receita + motor + formato.
- Um coordenador grava no SQLite. Fila limitada por RAM medida por tarefa e threads internas do motor. Começar com um render e medir antes de paralelizar. Cache de prévias com limite de disco. Evitar milhares de TIFFs intermediários. Executar subprocessos por argumentos sem shell e com prazo, validando caminhos reais, colisões e links.
- Arquivo temporário no destino, reabertura e validação de tamanho, ICC e integridade antes de promover sem sobrescrever. Registrar falha por foto e continuar quando seguro. Disco cheio pausa a fila. Guardar logs locais sem nomes pessoais, GPS ou miniaturas.

## Quando aprender com preferências

Guardar propostas aceitas, corrigidas e rejeitadas por versão, separando aceitação em massa de revisão individual. Comparar heurística, perfil fixo e regressão simples por tipo de câmera em ensaios reservados. Só adotar aprendizado se reduzir tempo e correções sem elevar falhas graves. Evitar usar a imagem pronta ou seus campos de edição como atributo de entrada. Estimar confiança pela taxa real de erro por faixa. Cenas fora da distribuição voltam à revisão.

Na [F09](../features/F09.md) isso está em três módulos sem interface: `fotolote/learning.py` (medidas, modelo, prova e uso, só numpy e `tone`), `learnstore.py` (exemplos e perfis, esquema 12) e `learner.py` (uma thread de baixa prioridade, fora da trava da sessão). O automático puro continua por baixo; o perfil soma uma diferença limitada e `tone.fit` decide por último. Perfil novo só entra se prever ensaios não vistos melhor que o puro e o atual. Um modelo mais forte entra como candidato em `learning.CANDIDATES`.

### Distribuição a verificar em F08

Conferir a versão selecionada nos [pacotes do RawTherapee](https://www.rawtherapee.com/downloads/) e a [licença do darktable](https://github.com/darktable-org/darktable/blob/master/LICENSE). Ambos usam GPLv3. O [rawpy](https://pypi.org/project/rawpy/) usa MIT, com dependências nativas e diferenças entre builds. No [Lensfun](https://github.com/lensfun/lensfun#license), distinguir biblioteca LGPLv3 e base CC BY-SA 3.0. Registrar a origem de cada componente efetivamente distribuído.

## Extensões propostas após a pesquisa de mercado

Referências e prioridades no [roadmap](../roadmap.md). Preparar os contratos nas features de origem sem antecipar a implementação dos módulos opcionais.

### Presets e resolução

Ordem de resolução proposta para F10 e F19: base do motor → regras de equipamento → modelo do ensaio → referência do grupo → adaptação individual → exceção explícita da foto. Bloqueio individual prevalece sobre recalcular em lote. Restrições de segurança continuam válidas e podem exigir revisão. Cada controle registra origem, valor anterior, operação, resultado e revisão. Resolver sempre a partir da base imutável. Não somar novamente ao abrir uma sessão.

Cada módulo declara identificador, versão, formatos, espaço de cor, etapa, dependências, incompatibilidades, parâmetros e limites, memória estimada, disponibilidade local e política de falha. Validar o grafo antes de agendar. Separar ordem de decisão da ordem física de processamento do motor. Geometria posiciona máscaras, mudanças de corte invalidam prévias dependentes e tamanho de saída determina a nitidez final. Reusar somente resultados cuja chave inclua os insumos, versões e perfis pertinentes.

Arquivos de configuração importados são dados não confiáveis. Validar esquema versionado, tamanho, faixas, campos desconhecidos e recursos locais. Não aceitar código, linha de comando, caminhos externos, URLs ou substituição de permissões. Mostrar diferenças e permitir cancelar a importação. Migrar por cópia. Preservar a versão anterior.

### Lote e revisão

Em F12, persistir uma tarefa por foto, etapa, revisão e destino quando aplicável. Reservar recursos antes de processar, liberar ao finalizar e limitar simultaneidade por memória e disco. Registrar execução, motivo de parada e tentativa. Usar repetição limitada apenas para erro transitório. Ausência de rosto é inaplicabilidade, falha do detector é execução incompleta e indisponibilidade do motor principal bloqueia suas dependentes. Não aceitar saída parcial como aprovada.

O resumo calcula estados exclusivos por foto, erros por etapa e arquivos por destino separadamente. Cada ação em lote pode ser desfeita como uma unidade. Se a aprovação mudar durante uma renderização, a saída antiga não entra na nova entrega. Ao retomar, verificar arquivo e versão antes de pular o trabalho. O modo sem supervisão usa as mesmas regras de aprovação do modo interativo.

Em F14–F18, máscaras automáticas, traços manuais e composições são revisões independentes. Armazenar transformações e origem da máscara. Na sincronização para outra foto propagar a intenção, por exemplo iluminar assunto, e recalcular a região. Nunca propagar identidade ou posição facial entre imagens. Descartar dados temporários de detecção quando não necessários.

## Implementado no L05 (F22 a F26)

- **Proposta automática** (`features.subject`, `tone.propose`, `tone.fit`, `tone.resolve`): mede o assunto, não a cena; protege branco e cor separadamente; suaviza a Exposição no grupo. `ReviewSession.redo_automatic` refaz só o que ninguém tocou.
- **Sessão**: banco na versão 8 (`alert_dismissals`). Gravação automática por foto (`autosave_controls`) com fusão de passos, limites de Desfazer separados para passos pequenos e de massa, aplicação a uma lista de fotos, listagem paginada (`overview`), releitura de fotos com falha (`retry_read`), marca "fora da gravação" sobre o estado antigo de revisão, modelo por foto com restauração.
- **Gravação**: `export._is_included` substitui a exigência de aprovação. O resumo informa as fotos gravadas antes que continuam na pasta.
- **Prévias**: miniatura de 240 px e prévia de detalhe de 2.400 px no mesmo cache, fora da trava geral do servidor, com trava por arquivo e teto próprio para o detalhe.
- **Geometria**: giro de −45° a +45° e corte livre no formato que já existia. A proposta automática continua limitada a 10°.
- **Tela**: três etapas. Blocos marcados em `static/app.js`: tira de fotos, bancada, gravação automática, visão geral, avisos, modelos, corte, visor.
- **Distribuição** ([F27](../features/F27.md)): `frozen.py`, `__main_app__.py`, `selftest.py`, `update.py`, `packaging/` e os fluxos em `.github/workflows/`.
