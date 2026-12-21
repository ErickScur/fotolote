# Protocolo de validação

## Conjunto de avaliação

Os 23 pares são material de descoberta. O piloto precisa de NEFs com as respectivas finais, idealmente incluindo os 22 faltantes e novos ensaios completos com fotos fáceis, difíceis e descartadas. Começar com 30–50 tomadas de cada condição disponível, depois ampliar. Separar palco, esporte, contraluz e ambiente interno. Incluir as duas câmeras. Reservar ensaios inteiros inéditos antes de ajustar regras. Jamais colocar uma rajada nos dois lados da avaliação.

Com autorização, guardar localmente o vínculo por sessão, fonte, versão e finalidade. Não versionar imagens, rostos, caminhos absolutos, geolocalização ou identificadores de equipamento. A referência pronta pode conter retoque ou recorte artístico. Avaliar luz, cor e composição separadamente. Não penalizar a ausência de remoção de uma pessoa na avaliação tonal.

## Teste com a fotógrafa

1. Medir a rotina atual em um bloco representativo. Em blocos comparáveis, alternar ordem entre fluxo manual e assistido para reduzir efeito de familiaridade. Contar seleção, ajuste, espera bloqueante, revisão, correção e exportação separadamente.
2. Mostrar em ordem aleatória a base neutra, perfil único e proposta adaptativa, sem revelar o método. Usar o mesmo monitor com gestão de cor, zoom igual e ampliação 100% para ruído, halos, olhos, pele e tecido. Registrar “aceito”, “ajuste leve”, “refazer” e motivo por dimensão.
3. Realizar auditoria técnica offline de clipping e pele, independente da interface sem avisos fotográficos (F35). Sortear pelo menos 10% das fotos por grupo, com mínimo de cinco ou todas se menor. Na primeira avaliação pequena inspecionar tudo. Registrar falhas graves e sua frequência na amostra auditada; conferir separadamente todas as falhas operacionais de leitura e gravação.
4. Relatar por cena e câmera o tempo ativo por 100 fotos, duração total, proporção sem ajuste, proporção em revisão, taxa de refação, cortes rejeitados e erros de leitura. Comparar clipping por canal e descontinuidade entre vizinhas. Diferença Lab só em regiões correspondentes e perfis normalizados. Uma média global não autoriza liberar um grupo ruim.

**Metas propostas para discutir**, ainda sem medições — reduzir pela metade o tempo ativo e aceitar ao menos 80% das propostas tonais sem ajuste em cada cenário validado. Qualquer perda de original, exportação silenciosamente ausente, corte grave ou pele estourada introduzida sem alerta bloqueia a liberação. Zero ocorrências observadas não elimina risco. Ampliar auditoria após falha.

## Escala

Registrar SO, CPU, RAM, disco, versão do motor e do perfil, formatos e megapixels. Em 50 fotos medir tempo mediano e p95 por etapa, bytes de cache e saída, memória de pico e concorrência. Estimar espaço de 2000 usando p95 por foto mais temporários simultâneos e margem. Medir o lote real antes de prometer duração. Repetir em 500 e 2000 com pausa e reinício. Comparar hashes das fontes antes/depois e reabrir as saídas.

Ficha de rodada — data, versão, máquina, grupos, tamanho, método, linha de base, minutos ativos e totais, aceitas/avaliadas, alertas, falhas, correções, decisão da fotógrafa e pendências. Manter evidências privadas fora do Git.

## Ensaio de uma noite sem supervisão

1. Cronometrar seleção, montagem de preset, ajuste de grupo, correção individual, exportação e conferência na rotina atual. Marcar o último horário em que precisou intervir e o primeiro em que conseguiu retomar outra atividade.
2. Comparar blocos equivalentes com perfil fixo, uma referência por grupo e adaptação por foto. Sortear a ordem. Não mostrar as finais ao algoritmo. Avaliar separadamente as favoritas que a triagem deixou de sugerir. Cronometrar também o trabalho da manhã seguinte.
3. Em teste controlado com cópias sintéticas, executar primeiro sem falhas e depois com interrupção, arquivo ilegível, detector ausente e disco desconectado. Medir intervenções bloqueantes, tarefas repetidas, falhas silenciosas, espaço e memória. Conferir que prévias pendentes não foram entregues. Exigir zero intervenção obrigatória na execução normal depois da confirmação inicial.
4. Para cada foto e destino esperado, verificar uma saída válida ou uma pendência explicada. Conferir amostras aleatórias e casos extremos por grupo. Nenhum corte grave, vazamento de máscara ou mudança de conteúdo sem autorização pode passar despercebido. Alertas de problemas opcionais não podem mascarar falha total.
5. Comparar pelo menos três ensaios de perfis distintos antes de generalizar. Reportar resultados por ensaio. Se a nova etapa custar mais tempo do que poupa, deixar desligada até nova medição.

Tempo líquido poupado = minutos ativos no fluxo anterior menos minutos ativos no novo fluxo, incluindo revisão, configuração e retrabalho. Reportar separadamente espera bloqueante e duração de máquina. Para projetar horas mensais, multiplicar a economia observada por tipo de ensaio pelo volume mensal real daquele tipo e dividir por 60. Sem esses dados, não estimar anos poupados.
