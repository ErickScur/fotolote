# Arquitetura proposta e pesquisa

## Experimento de motor

Começar com Python para coordenar arquivos, SQLite local e um adaptador para o revelador. A interface recebe uma receita independente do fornecedor. O motor pode mudar sem invalidar a seleção humana. O núcleo funciona sem rede ou GPU. No diagnóstico, o levantamento exercitou leitura via Pillow e rawpy e medições OpenCV no macOS. A [prova L01](features/F02.md) depois comparou os três reveladores.

| Candidato | Papel e justificativa | Prova antes de adotar |
|---|---|---|
| [RawTherapee CLI](https://rawpedia.pixls.us/command-line_options/) | Primeira opção. Sobrepõe perfis PP3 por ordem com -p. Adequado para base de câmera, cena e exceção. Permite saída TIFF de 16 bits | Fixar versão e perfil completo, isolar configurações do usuário, testar inicialização por arquivo, suporte ao NEF e reprodução entre sistemas |
| [darktable-cli](https://docs.darktable.org/usermanual/development/en/special-topics/program-invocation/darktable-cli/) | Comparador para RAW, histórico XMP próprio e estilos | Isolar configuração, medir custo, variação de padrões e fidelidade. XMP Adobe não garante equivalência |
| [rawpy/LibRaw](https://github.com/letmaik/rawpy) | Extração de prévia e controle neutro do experimento com WB da câmera. Permite inspecionar o sensor | Uma solução própria exigiria manter curvas, gestão de cor, ruído e nitidez. Não assumir que a prévia mostra recuperação disponível |
| [Lensfun](https://lensfun.github.io/) | Perfis ópticos quando houver correspondência inequívoca, preferencialmente dentro do revelador | Verificar modelo real, focal e versão da base. Testar distorção, vinheta e aberração separadas. Desligado se ambíguo |
| [Pillow ImageCms](https://pillow.readthedocs.io/en/stable/reference/ImageCms.html) e [OpenCV](https://docs.opencv.org/4.x/d1/de0/tutorial_py_feature_homography.html) | Orientação, conversão ICC e análise de prévias, pontos e linhas | Verificar MPO, imagens verticais, ICC ausente, fontes corrompidas e memória. Não quantizar o caminho RAW completo em 8 bits |

Para F02, revelar o mesmo arquivo com motor neutro, perfil fixo e proposta de cena. Gerar prévias no mesmo espaço, também comparar ampliações de rosto, tecido escuro e realces. Registrar receita, versão, perfil, tempo frio/quente e pico de RAM. Eliminar um motor se ele escrever junto à fonte ou variar silenciosamente com preferências globais. Comparar com a pronta sem usá-la como entrada. Reservar o teste cego para novos ensaios. Instalação separada no protótipo. Antes de empacotar, conferir licenças dos binários, modelos, perfis e bases, avisos e obrigações de redistribuição.

### Implementado no L01 · 19/12/2026

O núcleo `fotolote` grava [manifesto v1](features/F01.md) com hash e caminho relativo. O experimento valida os três pares da amostra, usa cópias e invoca um motor de cada vez com prazo, diretórios e preferências separados. O worker rawpy recebe a receita sem acesso programático à referência. O processo de comparação normaliza as prévias e monta HTML estático. A seleção provisória é rawpy neutro. O destino privado novo evita reusar saídas parciais. O relatório e a galeria só são gerados depois das verificações. SQLite para sessões do editor, fila recuperável, aplicação de ajustes em lote e distribuição permanecem propostas.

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

### Distribuição a verificar em F08

Conferir a versão selecionada nos [pacotes do RawTherapee](https://www.rawtherapee.com/downloads/) e a [licença do darktable](https://github.com/darktable-org/darktable/blob/master/LICENSE). Ambos usam GPLv3. O [rawpy](https://pypi.org/project/rawpy/) usa MIT, com dependências nativas e diferenças entre builds. No [Lensfun](https://github.com/lensfun/lensfun#license), distinguir biblioteca LGPLv3 e base CC BY-SA 3.0. Registrar a origem de cada componente efetivamente distribuído.

## Extensões propostas após a pesquisa de mercado

Referências e prioridades no [roadmap](roadmap.md). Preparar os contratos nas features de origem sem antecipar a implementação dos módulos opcionais.

### Presets e resolução

Ordem de resolução proposta para F10 e F19: base do motor → regras de equipamento → modelo do ensaio → referência do grupo → adaptação individual → exceção explícita da foto. Bloqueio individual prevalece sobre recalcular em lote. Restrições de segurança continuam válidas e podem exigir revisão. Cada controle registra origem, valor anterior, operação, resultado e revisão. Resolver sempre a partir da base imutável. Não somar novamente ao abrir uma sessão.

Cada módulo declara identificador, versão, formatos, espaço de cor, etapa, dependências, incompatibilidades, parâmetros e limites, memória estimada, disponibilidade local e política de falha. Validar o grafo antes de agendar. Separar ordem de decisão da ordem física de processamento do motor. Geometria posiciona máscaras, mudanças de corte invalidam prévias dependentes e tamanho de saída determina a nitidez final. Reusar somente resultados cuja chave inclua os insumos, versões e perfis pertinentes.

Arquivos de configuração importados são dados não confiáveis. Validar esquema versionado, tamanho, faixas, campos desconhecidos e recursos locais. Não aceitar código, linha de comando, caminhos externos, URLs ou substituição de permissões. Mostrar diferenças e permitir cancelar a importação. Migrar por cópia. Preservar a versão anterior.

### Lote e revisão

Em F12, persistir uma tarefa por foto, etapa, revisão e destino quando aplicável. Reservar recursos antes de processar, liberar ao finalizar e limitar simultaneidade por memória e disco. Registrar execução, motivo de parada e tentativa. Usar repetição limitada apenas para erro transitório. Ausência de rosto é inaplicabilidade, falha do detector é execução incompleta e indisponibilidade do motor principal bloqueia suas dependentes. Não aceitar saída parcial como aprovada.

O resumo calcula estados exclusivos por foto, erros por etapa e arquivos por destino separadamente. Cada ação em lote pode ser desfeita como uma unidade. Se a aprovação mudar durante uma renderização, a saída antiga não entra na nova entrega. Ao retomar, verificar arquivo e versão antes de pular o trabalho. O modo sem supervisão usa as mesmas regras de aprovação do modo interativo.

Em F14–F18, máscaras automáticas, traços manuais e composições são revisões independentes. Armazenar transformações e origem da máscara. Na sincronização para outra foto propagar a intenção, por exemplo iluminar assunto, e recalcular a região. Nunca propagar identidade ou posição facial entre imagens. Descartar dados temporários de detecção quando não necessários.
