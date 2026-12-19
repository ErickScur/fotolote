# O que muda nas fotos

Levantamento de 19/12/2026. [Leitura visual por foto](visual.md) · [Inventário técnico](metadados.md) · [Parâmetros do Lightroom](ajustes.csv) · [Medições nos pares](comparacao.csv).

## A descoberta que muda o projeto

As 24 exportações registram um nome de origem NEF no XMP. Há 23 correspondências visuais, mas apenas **3313** tem o negativo digital disponível. As outras 22 entradas são JPGs da cena, cinco delas com metade da largura e altura da final. A 5599 só existe pronta. Para estudar enquadramento e intenção, todos ajudam. Para testar um revelador RAW contra a referência, temos um único caso. Não usar a diferença JPG → pronta como receita óptica, de ruído ou exposição.

Nas 24 finais, exposição e sombras são positivas. Medianas de +1,04 EV e +58, com extremos de +0,35 a +2,50 EV e +3 a +100. Os realces caem em 19, os pretos em 23 e os brancos ficam em zero em 22. É recorrente abrir o assunto e manter profundidade. O efeito depende da cena. Em 3318 os pretos estão em −51 e a mediana das diferenças de luminosidade é **−5,46 L*** apesar de +0,42 EV. Um algoritmo que clareie tudo perderia esse exemplo.

## Onde compartilhar ajustes

Grupos analíticos por semelhança, sem presumir quantos ensaios foram feitos. Os controles são estados finais do processo Adobe 15.4. Podem incluir padrões e ajustes sincronizados. Não revelam a ordem dos cliques.

| Fotos | Padrão observado | Decisão para o produto |
|---|---|---|
| 3179, 3181, 3195–3197 | Palco, sombras +79 a +100, redução de ruído de luminância 56, nitidez 53. 3195 e 3196 têm +2,43 e +1,11 EV | Medir luz no assunto. Preservar fundo escuro e testar rosto a 100% |
| 3313, 3318, 3429, 3430, 3441 | Quadra, sombras +60, realces −26 e textura +5. 3429 monocromática, 3430 colorida | Reutilizar base tonal. Manter cor por padrão e oferecer P&B por escolha |
| 5396, 5397, 5457, 5458, 5473 | WB personalizado 5800 K e matiz +9 nas cinco. Textura +21 e claridade +18. Mesmo +0,49 EV em 5396/97, realces −100 e −40 | Compartilhar WB dentro da luz estável. Testar reflexos por foto. 5397 e 5457 têm retoque localizado do tipo heal_patchmatch, fora da automação |
| 5507–5509 | Realces −76, sombras +46 e vibração +19 nas três. Exposição +2,50, +1,04 e +1,53 EV | Usar como teste de contraluz. Mostrar proposta vertical da 5507 ao lado do quadro completo |
| 5592 e 5599 | 5592 tem saturação do amarelo −45. Em 5599, sombras +3 e brancos −31 | Não propagar correção seletiva pela proximidade numérica. Sem comparação de pixels em 5599 |
| 5657–5660 | Sombras +19 e realces −22. As últimas três têm Upright 1 e ângulo de corte zero | Separar perspectiva de rotação. Linhas de brinquedos podem induzir correção errada |

19 usam WB de captura. A variação de temperatura entre arquivos não prova intervenção manual. Seis registram recorte, cinco com ângulo diferente de zero. Em 5658–5660 a geometria muda mesmo sem HasCrop. Nenhuma registra LensProfileEnable ou AutoLateralCA ativos. Isso não exclui correção embutida pela câmera. Tratar lente como opção testável por equipamento. Não duplicar correção.

## Como conferir os dados

1. Associar pelo sufixo numérico único nesta pasta e validar pela cena. Ler o primeiro rdf:Description do XMP principal dos JPEGs finais, namespace Camera Raw. Verificar também ConvertToGrayscale no pacote e presença de RetouchAreas (indicador 0/1). Campos vazios significam ausência. Crop é normalizado. Os valores já foram aplicados à exportação.
2. Pillow 13 e LittleCMS identificaram **Adobe RGB (1998)** nas 24 prontas. Os 22 JPGs declaram sRGB no EXIF. Orientar por EXIF, usar a primeira imagem MPO e a prévia JPEG embutida do 3313 (sRGB assumido). Decodificar com draft RGB 1100×700, normalizar lado maior para 1200 com INTER_AREA e converter ICC para sRGB. A conversão limita cores fora de gama. Conferência independente com rawpy 0.28, half_size e WB da câmera decodificou o sensor do 3313 em 2016×3016. Essa revelação não entrou no CSV.
3. OpenCV 5.1, SIFT até 3500 pontos em cinza, dois vizinhos L2, razão abaixo de 0,73. Ajustar similaridade do antes para a pronta com RANSAC a 4 px. Entre 198 e 2054 correspondências aceitas por par. Cobertura é porcentagem da **final** coberta pelo antes. Zoom relativo aos lados maiores normalizados. Ângulo em graus no sistema com Y para baixo, sinal oposto ao CropAngle nos giros simples. Perspectiva, retoque e paralaxe deixam erro residual.
4. Na interseção, após alinhamento e filtro gaussiano 9×9 sigma 2, converter RGB float 0–1 em Lab. L10/50/90 são percentis antes (a) e depois (b). dL, da, db são medianas das diferenças por pixel, final menos entrada. Em 21 de 23 dL é positivo. Não medem pele isoladamente, intenção, EV ou qualidade. Na 3429 a conversão P&B impede interpretar db como aquecimento.

Equipamento declarado nas finais: D7000 com 70–200 mm f/2.8 (5), D750 com 70–200 mm f/2.8 (13) ou 50 mm f/1.4 (6). A descrição focal não basta para escolher a versão da lente.
