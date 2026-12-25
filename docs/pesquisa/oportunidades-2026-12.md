# O que pode entrar no Fotolote

Pesquisa de 24/12/2026, para análise. **Nada aqui está aprovado nem implementado.** O estado das fichas continua no [índice](../INDEX.md). As ideias foram organizadas em lotes no [roadmap](../roadmap.md), que vale quando a ordem daqui for diferente.

**Como ler**

- **Esforço**: P (pequeno), M (médio), G (grande).
- **Confirmado**: um segundo agente conferiu a fonte ou o código. Não quer dizer que foi testado com a fotógrafa.
- **Medida sintética**: feita com imagem artificial de 24 MP, na máquina de desenvolvimento e com outros programas rodando. Vale como ordem de grandeza.
- **Alegação do fornecedor**: está no site de quem vende e ninguém independente confirmou.

**Conteúdo**: [1. Em uma página](#1-em-uma-página) · [2. Perguntas](#2-perguntas-que-mudam-a-ordem) · [3. Problemas achados](#3-problemas-achados-no-código) · [4. Ordem sugerida](#4-ordem-sugerida) · [5. Catálogo de ideias](#5-catálogo-de-ideias) · [6. Mercado](#6-mercado) · [7. Outros fotógrafos](#7-abrir-para-outros-fotógrafos) · [8. Licenças e fotos de crianças](#8-licenças-e-fotos-de-crianças) · [9. O que não fazer](#9-o-que-não-fazer) · [10. Decisões a rever](#10-decisões-atuais-que-a-pesquisa-questiona) · [11. O que não sabemos](#11-o-que-ainda-não-sabemos) · [12. Método](#12-como-a-pesquisa-foi-feita)

## 1. Em uma página

**Recomendação: corrigir o que já existe, medir onde está o erro da edição automática e só depois construir recurso novo.**

1. **A gravação pode ficar cerca de 1,5 vez mais rápida sem mudar um pixel.** Hoje leva de 10 a 13 s por foto na medida sintética, algo como 5,5 a 7 horas para 2 mil fotos em um destino. O programa já sabe trabalhar em faixas paralelas, mas não usa isso no ruído e na nitidez automáticos.
2. **Algumas fotos podem estar saindo com um quarto da resolução.** Em 5 fotos antigas analisadas, o JPG da câmera tinha 2464×1632 e o NEF, 4928×3264. O programa usa o JPG do par e não avisa. A primeira correção é grátis: conferir se a D7000 está em JPG Grande.
3. **A sugestão "a mais nítida" não enxerga foco errado.** Ela mede uma miniatura de 256 px. Num teste sintético, um desfoque de 1,5 a 3 px no original passou despercebido.
4. **Não sabemos por que o automático ainda fica longe das finais dela.** O erro mediano é 11,84 (delta E, a distância de cor entre duas imagens). Pode ser previsão ruim, falta de controle de contraste ou ajuste local. Um experimento com os 130 pares existentes responde isso antes de gastar meses no lugar errado.
5. **O concorrente mais próximo é brasileiro.** A Automagic, do mesmo criador da Paleta do Bruxo, seleciona e edita no computador, em português, por R$ 97 por mês ou R$ 997 por ano. "Local e em português" já não basta como diferencial.
6. **O Lightroom Classic 16.1 já cobre boa parte da lista de desejos**: seleção com foco e olhos, máscaras por IA, manchas de pele e redução de ruído por IA, inclusive em JPEG. Vale evitar refazer o que ela talvez já pague.

**Onde o Fotolote pode ganhar** (inferência): do cartão à entrega em uma tela simples, vários destinos conferidos, fila noturna, uso sem internet e sem login, luz igual dentro do grupo e aprendizado com as correções dela.

## 2. Perguntas que mudam a ordem

Custam minutos e evitam trabalho errado.

| Pergunta para a fotógrafa | O que muda |
|---|---|
| O JPG da D7000 está em **Pequeno** ou **Grande**? Foi de propósito? | Resolve na câmera ou exige usar o NEF nesses casos |
| Grava NEF+JPG sempre? O NEF chega ao computador? | Define se vale mexer na revelação do NEF |
| Em que etapa vão as horas: escolher, luz e cor, corte, retoque, gravar ou enviar? | É a pergunta mais importante. Define a prioridade inteira |
| Qual a versão do Lightroom? A assinatura está ativa? Usa Auto, Sincronizar ou Seleção Assistida? | Evita refazer o que ela já tem |
| O que ainda a leva ao Photoshop? | Decide se retoque e "ida e volta" valem a pena |
| Usa o Banlek Uploader? Como apaga uma foto já publicada? | Decide a entrega por pasta vigiada |
| Já perdeu fotos? Como copia o cartão hoje? | Decide a importação com duas cópias |
| Sente falta de um controle de contraste? E de atalhos para luz e cor? | Decide F16 e o ajuste por teclas |

## 3. Problemas achados no código

São defeitos ou lacunas, não recursos novos. Cada correção ainda precisa de aprovação.

| Problema | Efeito | Evidência | Esforço |
|---|---|---|---|
| Ruído e nitidez automáticos usam uma só linha de processamento | Gravação lenta e pico de memória alto | Em faixas, a etapa caiu de 8,2 s para cerca de 4 s com **diferença zero de pixel**. A foto inteira iria de 12,7 s para uns 8,5 a 9 s (estimativa) | P |
| A conferência do arquivo gravado converte as cores da imagem inteira só para descartar | Cerca de 0,66 s a mais por arquivo de 24 MP | Medida sintética. `validate_output` (`fotolote/export.py`) já tem um caminho mais leve para fotos grandes | P |
| A sugestão de foto mais nítida mede em 256 px | Pode elogiar foto fora de foco | `STACK_THUMB = 256` em `session.py` (`fotolote/session.py`). Teste sintético | P a M |
| Nenhum aviso quando o JPG é menor que o NEF | Entrega com 4 MP em vez de 16 | [Metadados](../analise/metadados.md) de 5 fotos. Não sabemos se ainda acontece | P |
| Revelação do NEF sem fixar `adjust_maximum_thr` | Até cerca de 0,4 EV de variação entre NEFs vizinhos (estimativa) | O laboratório (`raw.py` (`fotolote/raw.py`)) fixa em 0. A prévia, a gravação e o `develop.py`, não. Só afeta quem edita pelo NEF | P |
| JPG em Adobe RGB sem perfil embutido é recusado | A foto vira "falha de leitura" | `color.py` (`fotolote/color.py`), testado com sintéticas. As fotos dela eram sRGB | P |
| CR3, ARW e outros formatos somem sem aviso | A pessoa acha que perdeu fotos | Testado com sintéticas. Importa para outros fotógrafos | P |
| O detector de rosto existe no código, mas não vai no instalador | A luz é medida pelo centro da foto, nunca pelo rosto | `fotolote.spec` (`packaging/fotolote.spec`) exclui `cv2` | M a G |
| Ao arrastar um controle, a prévia espera parar e ainda calcula ruído e nitidez | Resposta lenta | 275 ms contra 136 ms sem os filtros (sintética) | P |
| A gravação cria primeiro um arquivo vazio com o nome final | O uploader do Banlek **poderia** enviar um arquivo vazio | Confirmado no código. O efeito no uploader não foi testado | Testar antes |
| Foto corrigida e regravada sai com outro nome (`_r…`) | Pode duplicar no Banlek | Confirmado no código. É consequência da garantia de nunca sobrescrever | Testar antes |

**Cuidado com o detector de rosto.** Em simulação com a mesma cena, a regra atual clarearia pele escura em 1,29 EV e pele clara em 0,13 EV. Ligar o detector sem limitar isso pioraria fotos.

## 4. Ordem sugerida

### Etapa 0 · Sem código

1. Fazer as [perguntas](#2-perguntas-que-mudam-a-ordem).
2. Conferir na câmera: JPG **Grande** e **Fine**, sRGB, D-Lighting Ativo desligado, relógio certo nas duas. O arquivo cresce: um ensaio da D7000 em NEF+JPG Grande chega a uns 54 GB em 2 mil fotos (estimativa).
3. Cronometrar um ensaio real por etapa, separando trabalho de espera. O programa já conta o próprio tempo ativo. Falta o que acontece fora dele.
4. Testar o Banlek Uploader com fotos sintéticas: arquivo vazio, subpasta, nome repetido e foto corrigida.
5. Comparar o Auto do Lightroom com o do Fotolote nas mesmas fotos. Usa fotos privadas, então pede autorização própria.

### Etapa 1 · Consertos rápidos

Gravação em faixas, conferência mais leve, rascunho sem filtros, nitidez medida no tamanho certo, aviso de JPG pequeno e aviso de arquivo não aceito. Dá resultado visível com pouco risco.

**Como provar**: pixels idênticos, tempo e memória em 300 fotos reais no notebook dela, e acerto da sugestão em 50 rajadas que ela mesma escolheu.

### Etapa 2 · Medir o teto da edição automática

Para cada um dos 130 pares, calcular a menor distância possível até a final dela, em degraus:

1. automático de hoje;
2. melhor combinação dos 6 controles atuais;
3. a mesma coisa com contraste, depois com matiz e saturação;
4. curva e cor totalmente livres;
5. o que sobra, que só ajuste local, corte ou retoque resolvem.

| Se a maior queda estiver em | O próximo investimento é |
|---|---|
| 1 → 2 | Prever melhor: calibrar o ensaio, medir o rosto, igualar a sequência |
| 2 → 3 ou 4 | Controles novos: contraste, matiz, curva (F16) |
| Resto depois de 4 | Luz local e máscaras (F14) |

No mesmo passo, contar o que as finais trazem gravado pelo Lightroom: corte, ângulo, máscaras, contraste e clareza. Em 24 finais já tabeladas, **22 usam Clareza** e **6 têm corte**.

**Limite**: os 130 pares já serviram para descobrir coisas. Podem descartar uma ideia, mas não confirmar. Confirmar exige ensaios novos, de preferência 8 e no mínimo 5.

### Etapa 3 · O que a medida apontar

Construir **uma** das trilhas acima. Em paralelo, se ela quiser, as duas ideias de gesto rápido, que não dependem da medida: ajuste por teclas e "somar a mesma mudança" às fotos marcadas.

### Etapa 4 · Triagem

Triagem só com teclado, rostos ampliados lado a lado e foco medido no rosto. Depende de resolver a licença do detector.

### Etapa 5 · Antes e depois da edição

Importar do cartão com duas cópias conferidas, perfis por destino, relógio das câmeras e painel de espaço.

### Etapa 6 · Outros fotógrafos

Conversar com 5 a 10 antes de gastar com loja, certificado ou novas câmeras. Ver [seção 7](#7-abrir-para-outros-fotógrafos).

## 5. Catálogo de ideias

"Quem": **ela** é a fotógrafa atual, **outros** são novos usuários.

### 5.1 Edição automática melhor

| Ideia | O que muda na prática | Quem | Esforço | Ficha | Cuidado |
|---|---|---|---|---|---|
| Medir o teto por degraus | Decide onde investir | Os dois | P a M | F39, F40 | É diagnóstico, não treino |
| Contraste, matiz e vibração | Mais corpo na foto; corrige verde de quadra e magenta de palco | Os dois | M a G | F16 | Mudar o motor desativa o perfil aprendido até novo treino. Receitas antigas precisam sair idênticas |
| Igualar a sequência foto a foto | Rajada em LED ou ginásio sai com luz e cor parecidas | Os dois | M | F21, F22, F31 | Já existe para luz e calor por grupo. Falta verde-magenta e o recorte por rajada |
| Calibrar o ensaio com poucas fotos | Ela acerta de 3 a 8 fotos e o resto acompanha | Os dois | M | F09 | Já existe em parte: "ensaio atual" da F09 e "Ajustar cada foto". Comparar com isso |
| "Comece por estas" | O programa indica quais fotos ajustar primeiro | Os dois | M | F09 | Um [estudo preliminar](https://arxiv.org/pdf/2611.29307) com um fotógrafo viu que usar as primeiras fotos do ensaio foi pior que sortear |
| Foto modelo: "quero neste estilo" | Leva luz e calor de uma foto pronta para o grupo | Os dois | M | Nova | Sem controle de contraste, só aproxima. Fundo diferente engana a conta |
| Aprender com entregas antigas | Começa mais perto do gosto dela | Os dois | G | F09, F38 | Pede **autorização nova**: a D24 cobre só o que foi feito no programa |
| Segurar o estouro sem escurecer a foto | Contraluz e palco menos escuros | Os dois | M a G | F22 | Só afrouxar a proteção já foi testado: ajudou 1 ensaio e piorou 3 |
| Sombras e realces locais, sem IA | Abre o rosto e segura a janela | Os dois | M a G | F14, F16 | As finais dela têm sombras **mais** fundas. Só fazer se o teto pedir |
| Exposição pelo rosto | Criança clara em palco e contraluz | Os dois | M a G | F22, D16 | Limitar o efeito do tom de pele e medir tudo de novo |
| NEF parecido com o JPG da câmera | NEF deixa de abrir escuro | Outros | M | F02 | Com par NEF+JPG não muda nada, porque a D20 usa o JPG |
| JPG pequeno: usar o JPEG grande de dentro do NEF | Recupera os 16 MP com a cor da câmera | Ela | M a G | Nova, D20 | Confirmar antes se o NEF dela traz esse JPEG em tamanho cheio |
| Ruído que preserva contorno e limpa mais a cor | ISO alto mais limpo sem mexer em nada | Os dois | P a M | F30 | Custa de 0,9 a 1,7 s a mais por foto. Entrar depois da gravação em faixas |
| Força de ruído por câmera | D7000 limpa mais cedo que a D750 | Os dois | P | F30 | A D7000 fica cerca de 1,3 ponto atrás no [DxOMark](https://www.dxomark.com/Cameras/Compare/Side-by-side/Nikon-D7000-versus-Nikon-D750___680_975) |
| Ruído por IA na fila noturna | Resgata fotos muito ruidosas | Os dois | G | Nova | Só NEF. Contar antes quantas fotos passam de ISO 3200. O Lightroom já faz |
| Medir cintilação em rajadas | Diz se a quadra precisa de correção própria | Os dois | P | F11 | Exige ISO e branco fixos no teste |
| Conta-gotas de branco | Um clique em algo branco acerta a cor do grupo | Os dois | M | Nova | Luz colorida de palco não deve ser neutralizada |

### 5.2 Triagem e rostos

| Ideia | O que muda na prática | Quem | Esforço | Ficha | Cuidado |
|---|---|---|---|---|---|
| Medir o foco no tamanho certo | A sugestão da rajada passa a valer | Os dois | P a M | F11 | Descontar o ruído, que hoje conta como detalhe |
| Triagem só com teclado | Uma tecla decide e já avança | Os dois | M | F11 | Hoje X marca, mas não avança |
| Rostos ampliados lado a lado | Vê olhos e foco sem dar zoom em cada foto | Os dois | M | F11 | A comparação com zoom já existe. Falta o recorte do rosto |
| Usar o ponto de foco da Nikon | Confere a nitidez onde a câmera focou | Os dois | M | F11 | Os dados ficam em área própria da Nikon e pedem um leitor novo |
| Várias boas, em vez de uma vencedora | Ajuda na venda avulsa | Os dois | P | F11 | Não virar selo ou nota |
| Preparar tudo ao abrir a pasta | Parecidas e foco já prontos quando ela senta | Os dois | P a M | F11, F28 | Custa processador do notebook |
| Aviso de olhos fechados | Aponta piscada nas parecidas | Os dois | M | F11 | A F35 retirou avisos a pedido dela. Só se ela pedir, e nunca descartar sozinho |
| "Mais fotos deste rosto" | Confere se nenhuma criança ficou de fora | Os dois | G | F42 | Dado sensível de criança. O Banlek já busca por selfie |
| Foto-divisória | Um cartão fotografado separa cada aluno, sem reconhecer rosto | Outros | M | Nova | A [GotPhoto](https://help.gotphoto.com/en/support/activate-access-codes-and-organize-photos-qr-cards-only) usa essa ideia em escolas |

### 5.3 Velocidade

| Ideia | Ganho esperado | Esforço | Ficha | Cuidado |
|---|---|---|---|---|
| Gravar em faixas paralelas | Cerca de 1,5 vez na foto inteira | P | F28 | Entregar só isso primeiro. Revelar duas fotos ao mesmo tempo rendeu de 0 a 20% a mais e gasta memória |
| Conferência mais leve | Cerca de 0,66 s por arquivo | P | F13 | Deixa de converter as cores na conferência. Dizer isso na ficha |
| Rascunho sem filtros ao arrastar | Cerca de 2 vezes no servidor | P | F28 | Trocar também a espera de 110 ms, que reinicia a cada movimento |
| Memória de prévias maior | Menos espera ao voltar numa foto | P | F28 | Hoje 200 MB. Guarda mais cópias privadas, então precisa de limpeza |
| Resposta curta do servidor | Marcar fotos sem demora em ensaios de 2 mil | M | F28 | Já existe em parte |
| Filtros compilados | Pode ser grande, não medido | M a G | F28 | Dependência nova e pixels diferentes |
| Prévia na placa de vídeo pelo navegador | Ajuste na hora | G | Nova | Segunda versão do motor. Só se a etapa 1 não bastar |
| Exportação na RTX 2060 | Hipótese | G | Nova | Último recurso. Não ajuda quem não tem placa |

Todos os tempos são de JPEG sintético. **NEF e fotos reais não foram medidos.**

### 5.4 Menos cliques

| Ideia | O que muda na prática | Quem | Esforço | Ficha | Cuidado |
|---|---|---|---|---|---|
| Ajuste por tecla e roda | Muda luz e calor olhando só a foto | Os dois | P em uma foto, M em várias | Nova | Usar as teclas que ela já conhece do Lightroom. O Capture One tem o [Speed Edit](https://support.captureone.com/hc/en-us/articles/360015629178-Speed-Edit) |
| "Somar a mesma mudança" | +0,3 de luz em todas, cada uma mantendo o próprio ajuste | Os dois | P a M | F36 | A operação já existe nos modelos prontos. Falta o gesto na bancada |
| Repetir o ajuste da foto anterior | Uma tecla | Os dois | P | F36 | Copiar para as marcadas já existe |
| Referência fixa ao lado | Evita que o olho "escorregue" ao longo da noite | Os dois | P | F23 | Tira espaço da foto em 1280×720 |
| Letras e botões maiores | Menos esforço de madrugada | Os dois | M | F37 | Testar antes o zoom do Windows |
| Três versões da foto típica | Escolhe entre mais clara, mais encorpada ou como está | Os dois | M | F41 | Escolha forçada pode ensinar errado ao aprendizado |
| Conferência opcional por exceção | Ver primeiro as que mais destoam do grupo | Os dois | M | F25 | Contraria a F35. Só com pedido dela |
| Medir a consistência dela | Reeditar 20 fotos já entregues mostra o menor erro realista | Ela | P | F40 | Custa alguns minutos dela |

### 5.5 Corte e geometria

| Ideia | O que muda na prática | Esforço | Ficha | Cuidado |
|---|---|---|---|---|
| Contar cortes e ângulos das finais | Mostra se há tempo a ganhar | P | F07, F40 | O arquivo final guarda os valores. A conta bateu no pixel em 6 finais |
| Traçar uma linha para endireitar | Um gesto, como no Lightroom | P | F26 | Mais um comando numa tela que precisa ser simples |
| Abrir o corte já travado em 3:2 | Evita formato estranho | P | F26 | Os 6 cortes tabelados são 3:2. Manter fácil inverter para foto em pé |
| Endireitar o ensaio inteiro, com conferência | Cada foto com o próprio ângulo | M | F07 | A F26 tirou isso da tela. O estimador só foi testado com sintéticas, e linhas de quadra enganam |
| Respeitar pessoas ao cortar | Não decepa cabeça ou pé | M a G | F07 | Depende de detector. Num corte já no tamanho máximo, quase não há folga para deslizar |
| Cortes 3:4, 9:16 e 15×21 em lote | Pronto para redes e impressão | M | F07 | 1:1, 4:5, 3:2 e 16:9 já existem, foto a foto |

**Não cortar sozinho.** Três em cada quatro finais tabeladas não têm corte, e os cortes fortes são escolha de composição.

### 5.6 Máscaras, pele e criativo

| Ideia | O que muda na prática | Esforço | Ficha | Cuidado |
|---|---|---|---|---|
| Mandar escolhidas ao Photoshop e receber de volta | Retoque pesado no programa que ela conhece, entrega certa no fim | M | Nova, F13 | Uma das ideias mais baratas desta área e sem sobreposição. Serve também para usar com a Paleta |
| Máscara de pessoa e de pele | Clarear pessoas ou acalmar vermelho sem pintar | M a G | F14 | O modelo aberto do [MediaPipe](https://storage.googleapis.com/mediapipe-assets/Model%20Card%20Multiclass%20Segmentation.pdf) piora em contraluz. Só depois do teto |
| Pincel que respeita a borda | Corrige onde o automático erra | M | F14 | O Lightroom já tem |
| Vermelhidão e brilho da pele, sem IA generativa | Criança corada fica natural | M a G | F15 | Congelada até haver pedido. Nunca ligar por padrão |
| Clicar para selecionar | Marca bola, bolo ou uma pessoa | G | F14 | Última fase |
| Visual pronto em um clique (`.cube`) | Aplica um estilo de cor | M | F16 | Baixo impacto nas horas dela |
| Correção de lente | Menos distorção | M | F07 | A câmera pode já ter corrigido o JPG. Corrigir duas vezes estraga |
| Molduras e fotolembrança | 10×15 pronto para vender na festa | M | F18 | Perguntar antes. O [programa da DNP](https://support.fotomaster.com/articles/dnp-hot-folder-printing-arm-devices-surface-pro-11) já imprime por pasta |

### 5.7 Cartão, câmera e arquivo

| Ideia | O que muda na prática | Quem | Esforço | Ficha | Cuidado |
|---|---|---|---|---|---|
| Trazer do cartão com duas cópias conferidas | Um botão copia para SSD e HD e confere | Os dois | M a G | Nova | Só dizer "pode formatar" com teste real. Ao mover para o HD depois, volta a ter uma cópia só |
| Painel de espaço e de cópias | Mostra quantos ensaios cabem e quais têm só uma cópia | Os dois | M | F20, F34 | Não apagar nada na primeira versão |
| Avisar que o JPG veio pequeno | Descobre antes de entregar | Os dois | P | Nova | Uma vez por ensaio |
| Guia de uma página da câmera | Fotos mais iguais já na captura | Ela | P | Documento | Não mudar tudo no meio da coleta de pares |
| Acertar o relógio das duas câmeras | Ordem certa da festa | Os dois | M | F03 | Mexe em grupos, ordem e banco |
| Conferir a câmera pelos arquivos | "D7000: JPG pequeno, D-Lighting ligado" | Os dois | M | Nova | Formato próprio da Nikon. Não virar lista de avisos |

**Conta de espaço**: a medida do projeto dá cerca de 83 GB por 2 mil pares NEF+JPG. Cabem uns 2 ensaios nos 200 GB do SSD e 6 nos 500 GB do HD. Para copiar do cartão sem esperar o Fotolote, existe o [Stow](https://photorumors.com/2026/07/25/stow-a-free-tool-to-verify-your-camera-memory-card-backups-before-you-format/), gratuito, que não foi testado por nós.

### 5.8 Entrega e venda

| Ideia | O que muda na prática | Quem | Esforço | Ficha | Cuidado |
|---|---|---|---|---|---|
| Pasta que o Banlek Uploader já vigia | Exporta e as fotos sobem pelo programa oficial | Os dois | Testar, depois P a M | F13 | O [uploader](https://apps.apple.com/br/app/banlek-uploader/id6753926211?mt=12) é grátis. O PC não pode suspender |
| Perfis por plataforma | Arquivo já sai no limite de cada uma | Outros | P | F13 | Banlek não publica limite. Para ela o ganho é pequeno |
| "Não vender esta" | Sai do Banlek e da prova, mas vai no pen drive | Os dois | M | F13 | "Não gravar" já tira de tudo. Não criar um controle confuso |
| Colar a mensagem do cliente | "Quero a 12, 45 e 103" vira pasta pronta | Os dois | P | Nova | Mostrar dúvidas, nunca adivinhar o número |
| Primeira leva | 20 a 30 fotos prontas na mesma noite | Os dois | P | F12, F13 | A Fotto diz que [metade das vendas avulsas](https://blog.fotto.com.br/venda-de-fotos-avulsas/) sai em 24 h. É alegação dela |
| Folha de contato numerada | PDF para o pai ou o time escolher | Os dois | P | Nova | A galeria do Banlek já cumpre esse papel |
| Onde esta foto foi gravada | Atende pedido de remoção ou troca | Os dois | P | F06 | O programa não sabe o que foi publicado |
| Nomes sem repetição entre ensaios | Uma foto não substitui outra | Os dois | P | F13 | Dentro do ensaio já é resolvido |
| Ficha do evento | Nome e data preenchem pastas e legenda | Os dois | P a M | F10 | Só o nome obrigatório. Nunca nome de criança |
| Gravar DPI no JPEG | Fotto pede pelo menos 150 | Outros | P | F13 | Não muda a qualidade |

**Limites das plataformas**

| Plataforma | Limite de arquivo | Custo ao fotógrafo |
|---|---|---|
| Banlek | JPEG em alta e [mínimo de 5 fotos](https://banlek.com/fotografo/central-de-ajuda/detalhes/19-como-criar-album). Tamanho máximo não publicado | Até 10% no grátis e 9% no Infinity (R$ 97 por mês ou R$ 970 por ano) |
| Fotop | [Lado maior de 3000 a 6000 px, até 4 MB](https://faq.fotop.com/portal/en/kb/articles/tutorial-prepare-photos-for-upload), nome único e sem acento. A D750 gera 6016 px e não passa | [8 a 15%](https://faq.fotop.com/portal/en/kb/articles/is-there-any-cost-to-use-fotop) |
| Fotto | [2 a 6 MB, 150 DPI ou mais](https://ajuda.fotto.com.br/hc/pt-br/articles/22440549254029-Como-preparar-suas-fotos-para-vender-na-Fotto) | 10% |

## 6. Mercado

Preços vistos em 24/12/2026. Promoções mudam.

### 6.1 Paleta do Bruxo e Automagic

**Paleta do Bruxo.** Continua na [versão 3.1.17](https://eliasmarques.com/novidades/), agora com 298 overlays de Natal. O [site](https://eliasmarques.com/) mostra R$ 177 por ano na promoção e R$ 257 depois. Sem Photoshop, só a parte de pele funciona. O forte dela é arte, pele e acabamento, foto a foto ou em lote. Não achamos correção de luz por grupo documentada nem avaliação independente. Complementa a [ficha anterior](paleta-do-bruxo.md).

- **Aproveitar a ideia**: intensidade única por efeito, lote por módulos, controles de pele separados (poros, vermelhidão, calor).
- **Não disputar**: acervo de overlays. Não copiar arquivos nem parâmetros; os termos proíbem.

**Automagic.** [Seleciona, corrige luz, cor e corte](https://www.automagicphoto.com/) no computador e envia para Lightroom Classic, Photoshop ou pasta. Custa R$ 97 por mês ou R$ 997 por ano, em 2 máquinas. O "Perfil Rápido" calibra um preset com fotos de exemplo. Exige login, não tem teste grátis (reembolso em 7 dias) e a [política](https://www.automagicphoto.com/privacy) prevê coleta de dados de uso e de erros.

- É o produto que mais vale comparar com o nosso. Testar exige Lightroom Classic, conta paga, CPF e **autorização para usar fotos de clientes** num programa com telemetria.

### 6.2 Outros produtos

| Produto | Preço | O que aprender | Limite |
|---|---|---|---|
| [Aftershoot](https://aftershoot.com/blog/aftershoot-pricing-tiers/) | US$ 10 a 15 por mês (seleção), US$ 30 a 35 (edição), US$ 45 a 55 (pacote) | Roda local. Cada controle do perfil pode [somar, fixar ou ficar desligado](https://support.aftershoot.com/en/articles/14700798-how-to-adjust-aftershoot-ai-profiles) | Perfil pede 2.500 edições. Um fotógrafo [deixou de recomendar](https://picturestoryteller.com/2026/02/20/my-follow-up-on-aftershoot-i-no-longer-recommend-it/) a seleção |
| [Imagen](https://imagen-ai.com/pricing.md) | US$ 0,05 por foto, mínimo de US$ 7 por mês, ou US$ 129 a 165 ilimitado | Corrige [luz piscante de ginásio](https://imagen-ai.com/solution/need-an-anti-flicker-photo-fix-for-volume-sports/) foto a foto | Nuvem. Perfil pede 2 mil edições ou mais |
| [Neurapix](https://www.neurapix.com/media/consistency) | US$ 0,04 por foto ou US$ 49,95 por mês | Considera a coleção inteira para manter consistência | Depende do Lightroom |
| [Narrative](https://narrative.so/pricing) | US$ 10 a 60 por mês | [Rostos ampliados](http://help.narrative.so/en/articles/7337371-zoom-and-close-ups-in-narrative) e triagem por teclado | Não faz a entrega completa |
| [Photo Mechanic](https://docs.camerabits.com/support/solutions/articles/48001252734-photo-mechanic-pricing-and-information) | US$ 149 por ano ou US$ 299 vitalício | Cópia do cartão para dois destinos e renomeação | Não edita |
| Capture One | Não conferido | [Match Look](https://support.captureone.com/hc/en-us/articles/22188770298269-Match-Look-Tool): copiar o visual de uma referência com intensidade | Caro e complexo para o caso dela |
| [Evoto](https://evoto.ai/payment) | R$ 389 no 1º ano (R$ 519 de tabela), 800 créditos | Retoque com cobrança em reais | Cobra por foto |
| [Retouch4me](https://retouch4.me/pricing) | US$ 145 por plugin, US$ 101,50 em promoção | Pele em módulos separados | Pede placa com 4 GB |
| [Paleta Mágica](https://paletamagica.com.br/) | R$ 67 vitalício | Preço de entrada brasileiro | Só dentro do Photoshop |
| [Adobe](https://www.adobe.com/br/creativecloud/plans.html) | Lightroom R$ 37,59 por mês; Fotografia R$ 62,68 | Ver abaixo | Assinatura |

### 6.3 O que o Lightroom Classic 16.1 já faz

| Recurso | Lightroom 16.1 | Fotolote hoje |
|---|---|---|
| Auto por foto em lote | Sim | Sim |
| Luz igual pelo conteúdo dentro do grupo | Não achamos | Sim |
| Aprender o estilo da pessoa | Não achamos | Sim, ainda sem ganho provado |
| Seleção por foco, olhos e semelhança | [Sim, no computador](https://community.adobe.com/questions-675/p-assisted-culling-feedback-thread-lrc-1627467/index6.html), com queixas de erro e lentidão | Só parecidas e nitidez |
| Máscaras e manchas de pele por IA | [Sim](https://community.adobe.com/announcements-673/lightroom-classic-16-0-is-here-ai-blemish-removal-depth-maps-mask-color-grading-glow-effects-more-1653735) | Não |
| Ruído por IA | [Sim, também em JPEG](https://research.adobe.com/news/lightroom-expands-ai-powered-denoise-to-support-every-photo/) | Não |
| Contraste, curvas e cor por faixa | Sim | Não |
| Vários destinos de uma vez | Sim | Sim, até 4 |
| Conferir o que foi gravado | Não achamos | Sim |

A Adobe [pede 8 GB de vídeo](https://www.pugetsystems.com/solutions/photo-editing-workstations/adobe-lightroom-classic/hardware-recommendations/) para a IA completa, e a placa dela tem 6 GB. A versão 16 também pede [Windows 11 24H2](https://www.lightroomqueen.com/whats-new-in-lightroom-2026-11/) e há [relatos de travamento](https://community.adobe.com/bug-reports-674/lrc-16-0-windows-11-crashes-freezes-system-hangs-and-broken-remove-brush-with-gpu-enabled-all-gone-with-gpu-off-regression-from-15-6-on-two-machines-nvidia-and-intel-arc-1655801).

**Consequência**: máscara completa, retoque de pele, painel de curvas e ruído por IA perdem prioridade para ela, a menos que a assinatura tenha acabado ou o Lightroom falhe no notebook.

### 6.4 Dores mais citadas

1. Triagem e edição demoradas.
2. Cor que muda dentro da mesma sequência, sob LED ou ginásio.
3. Prazo curto.
4. Programa lento ou caro.
5. Perda de arquivos. Em Santa Catarina, uma fotógrafa que [perdeu fotos de aniversário](https://www.tjsc.jus.br/web/imprensa/-/fotografa-perde-registros-de-aniversario-de-um-ano-e-tera-de-indenizar-mae-frustrada) foi condenada a indenizar a mãe.

A ordem é hipótese nossa. As pesquisas com números vêm de quem vende a solução. Na da [Zenfolio](https://zenfolio.com/sopi/2026-april/), com 4.916 fotógrafos, cerca de 70% dizem gastar de 26% a 75% do tempo editando.

## 7. Abrir para outros fotógrafos

**Recomendação: validar antes de vender.** Critério sugerido, com 5 a 10 fotógrafos de festa, palco e quadra:

- 6 em cada 10 terminam um evento sozinhos;
- redução mediana de 30% nos minutos ativos;
- 4 voltam para um segundo evento;
- 3 pagam.

É uma amostra pequena. Mostra se a dor existe e onde quebra, não o tamanho do mercado. O IBGE contava [105 mil MEIs](https://servicodados.ibge.gov.br/api/v3/agregados/9594/periodos/2022/variaveis/8862?localidades=N1[all]&classificacao=1761[60804]) na classe de fotografia e filmagem em 2022.

| O que falta | Caminho | Esforço |
|---|---|---|
| Câmeras | Hoje só JPG e NEF da Nikon. Canon e Sony são desenvolvimento, não teste | G |
| Aviso do Windows ao instalar | A [Microsoft Store](https://learn.microsoft.com/en-us/windows/apps/publish/partner-center/opening-a-developer-account) assina de graça. O Azure Artifact Signing [não atende o Brasil](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart). Certificado próprio é pago | M a G |
| Dados na versão da Store | O Windows [apaga a área privada](https://learn.microsoft.com/en-us/windows/msix/desktop/desktop-to-uwp-behind-the-scenes) ao desinstalar. Mover o banco antes | M |
| Licença e contrato | O repositório público está sem licença. Falta contrato de uso, política de privacidade e aviso reunido de terceiros | P a M |
| Fechar o código | Quebra o atualizador atual, que consulta o repositório público | Planejar antes |
| Empresa | Programação [não cabe no MEI](https://wetax.com.br/programador-pode-ser-mei-em-2026) (fonte secundária). Falar com contador | — |
| Preço | Hipótese a testar: R$ 39 a 49 por mês ou R$ 390 a 490 por ano, sem cobrar por foto e sem travar quem para de pagar | — |

**Posição possível**: "do cartão à entrega do evento". Só sustenta a promessa se a edição estiver no nível dos concorrentes.

Outras ideias só para esse público: importar preset do Lightroom, exportar ajustes para o Lightroom (reabre a D06), relatório de tempo sem dados pessoais e entrega separada por turma ou quadra.

## 8. Licenças e fotos de crianças

### 8.1 O que pode ser embutido

| Componente | Situação |
|---|---|
| rawpy e LibRaw | Livres para uso: MIT e LGPL 2.1 ou CDDL. O pacote não traz as partes GPL |
| [YuNet](https://github.com/opencv/opencv_zoo/issues/320) (acha rostos) | Pesos MIT, mas **treinado em fotos de uso não comercial**. A pergunta sobre uso comercial está sem resposta. Resolver antes de vender |
| [SCRFD em Open Images](https://huggingface.co/jeandudey/scrfd-500m-bn) e BlazeFace | Alternativas Apache 2.0. Menos testadas ou piores em rosto pequeno. Comparar |
| [OCEC](https://github.com/PINTO0309/OCEC) (olho aberto ou fechado) | MIT |
| MediaPipe, modelo de pessoa e pele | Apache 2.0. **Não usar o pacote Python**: versões novas [enviam estatísticas ao Google](https://github.com/google-ai-edge/mediapipe/issues/6291) |
| onnxruntime (roda os modelos) | MIT, mas vem com [telemetria ligada](https://github.com/microsoft/onnxruntime/blob/main/docs/Privacy.md). Desligar antes de carregar e testar a rede |
| [InsightFace](https://github.com/deepinsight/insightface), [RMBG 2.0](https://huggingface.co/briaai/RMBG-2.0), CodeFormer, SegFormer | **Não usar**: pesos ou modelo sem uso comercial livre |
| Bases FiveK, PPR10K, FFHQ, CelebAMask-HQ | **Não treinar com elas**: só pesquisa ou uso não comercial |
| darktable, RawTherapee, RapidRAW | Estudar as ideias. Não copiar código GPL ou AGPL |

### 8.2 Fotos de crianças

Isto não é parecer jurídico.

- **Editar no computador**: a LGPD vale, porque há venda. O programa ajuda por não enviar nada.
- **Achar onde está o rosto, sem dizer de quem é**: provavelmente tranquilo se nada do rosto for guardado. A ANPD [separa detecção de identificação](https://www.gov.br/anpd/pt-br/centrais-de-conteudo/documentos-tecnicos-orientativos/radar-tecnologico-biometria-anpd-1.pdf), num estudo sem força de norma.
- **Reconhecer a mesma pessoa (F42)**: medida de rosto é [dado sensível](https://www.planalto.gov.br/ccivil_03/_ato2015-2018/2018/lei/l13709.htm). Consultar advogado antes. Em dezembro de 2026 a ANPD [abriu processo](https://www.gov.br/anpd/pt-br/assuntos/noticias/anpd-instaura-processo-sancionador-contra-governo-do-parana-por-coleta-de-biometria-dos-estudantes) contra o governo do Paraná por biometria de alunos.
- **Vender no Banlek**: os [termos do fotógrafo](https://banlek.com/termos-de-uso/fotografo) vedam vender imagem de menor sem autorização dos responsáveis e põem a responsabilidade no fotógrafo. Também dão à plataforma licença ampla sobre as fotos, inclusive para divulgação. **Vale ler com calma**, pois festa infantil é o centro do trabalho dela.

## 9. O que não fazer

| Não fazer | Por quê |
|---|---|
| Treinar rede própria | São 130 pares comparáveis; os fornecedores pedem milhares |
| Mexer mais nas constantes com os mesmos 11 ensaios | Não sobra ensaio intocado para confirmar |
| Trocar para NEF em tudo | Em 8 de 9 ensaios a edição pelo NEF saiu mais escura que a final |
| Ligar o detector de rosto como está | Efeito desigual por tom de pele, rostos pequenos perdidos e licença em aberto |
| Galeria na nuvem, busca por selfie ou loja | Banlek, Fotto e Fotop já fazem, e quebra a promessa de não enviar fotos |
| Automatizar o login do Banlek | Não achamos API pública e já existe o uploader oficial |
| Assistente por texto ou voz | Voz no aparelho [não tem pt-BR](https://learn.microsoft.com/en-us/microsoft-edge/web-platform/speech-recognition-api). Teclas são mais rápidas para quem já edita |
| Revisão pelo celular | Abriria as fotos na rede, com ganho não demonstrado |
| Acervo de overlays ou plugin de Photoshop | Terreno da Paleta, trabalho foto a foto |
| Editor de álbum, vídeo ou slideshow | Fora do gargalo |
| Recuperar rosto ou inventar detalhe com IA | Muda a pessoa. [Um estudo](https://arxiv.org/html/2612.01644) viu piora no reconhecimento de rostos pequenos |
| Ampliar o JPG pequeno | O detalhe verdadeiro está no NEF |

## 10. Decisões atuais que a pesquisa questiona

Nada muda sem a sua palavra.

| Decisão | O que a pesquisa traz | Sugestão |
|---|---|---|
| **D20**: no par, usar o JPG | Boa quando o JPG é Grande. Perde resolução quando é Pequeno | Manter, com exceção para JPG menor que o NEF |
| **D24** e **F42**: reconhecer pessoas, sem tela para apagar | Conflita com o direito de eliminar dados, sobretudo de crianças | Rever antes de planejar a F42 e, em qualquer caso, antes de distribuir |
| **F35**: sem avisos estéticos | Muitos concorrentes vivem de avisos | Manter. Reabrir só se ela pedir |
| **F26**: sem endireitar em grupo | Pode poupar tempo, sem número confiável | Contar os cortes das finais e depois perguntar |
| **D06**: terminar no programa | Outros fotógrafos podem querer sair para o Lightroom | Manter até as entrevistas |
| **D17**: repositório público sem licença | Trava uso por terceiros | Decidir ao abrir o produto |
| **D42**: não mexer em pretos e sombras no automático | As finais têm mais contraste, mas a correção variou entre ensaios | Manter até a medida do teto |

## 11. O que ainda não sabemos

- **Onde vão as horas dela.** Sem isso, todo "impacto alto" é estimativa.
- Se o Fotolote é melhor ou pior que o Auto do Lightroom nas fotos dela.
- Se a D7000 ainda grava JPG Pequeno. A evidência são 5 fotos antigas.
- Tempo e memória com fotos reais no notebook dela.
- Se delta E prevê o que ela aceitaria sem mexer. Num [estudo preliminar](https://arxiv.org/pdf/2611.29307) com um fotógrafo, o menor erro coincidiu com a foto preferida em só 14% dos casos.
- Como o Banlek trata arquivo vazio, duplicado ou muito grande.
- Qualidade real da Automagic e da Paleta. Só lemos os sites.
- Reclame Aqui e Reddit bloquearam a leitura. Faltam queixas brasileiras independentes.

## 12. Como a pesquisa foi feita

- 43 agentes: 16 frentes, 16 verificações, um crítico, 5 frentes extras para as lacunas e 5 verificações delas.
- **328 achados**: 236 confirmados, 84 confirmados em parte, 7 sem verificação e 1 refutado. Onde houve correção, este texto usa a versão corrigida.
- O achado refutado dizia que o ruído por IA do Lightroom não funciona em JPEG. Funciona desde a versão 16.1.
- Os 57 links externos vieram das fontes lidas pelos agentes. Na conferência final, 11 não puderam ser reabertos automaticamente (bloqueio a robôs, falha de conexão ou formato do endereço), entre eles Aftershoot, Capture One, Evoto, Fotto, IBGE e a LGPD no Planalto. Abra no navegador antes de decidir por eles.
- Nenhuma foto foi aberta ou enviada. Nenhum código do produto mudou. Os testes usaram imagens sintéticas.
- As frentes: Paleta do Bruxo, edição por IA, triagem, venda no Brasil, dores, aprendizado, ruído, máscaras, rostos, cor e RAW, velocidade, experiência de uso, negócio, utilitários, código aberto, revisão do código, câmera, Lightroom, corte, fotos de crianças e plano de medidas.

**Documentos do projeto usados**: [visão](../VISION.md), [decisões](../DECISIONS.md), [roadmap](../roadmap.md), [L12](../agentic/lotes/L12.md), [análise das fotos](../analise/README.md), [comparativo](comparativo.md) e [Paleta do Bruxo](paleta-do-bruxo.md).
