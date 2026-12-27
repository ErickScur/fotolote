# Roadmap orientado ao tempo da fotógrafa

[Estado e dependências](INDEX.md) · [Pesquisa](pesquisa/comparativo.md) · [Validação](qa/protocolo.md)

A métrica principal é o tempo ativo entre inserir o cartão e terminar uma entrega conferida. Separar tempo de trabalho, espera que impede seguir e processamento que pode continuar enquanto ela descansa. Um recurso que economiza dez segundos em 600 fotos evita 100 minutos de trabalho se não criar retrabalho equivalente. É uma simulação, não uma previsão.

## Ordem dos lotes · 25/12/2026

Esta é a ordem atual. Ela cobre a [pesquisa de dezembro](pesquisa/oportunidades-2026-12.md) e tudo que ainda não tinha sido feito. Vem primeiro **o que traz mais resultado**, não o mais fácil. L13, L14, L15, L17, L18 e L26 estão fechados. O [L26](agentic/lotes/L26.md) foi um lote intermediário de desempenho no Windows, pedido pelo dono em 27/12/2026 (D64). O próximo é o L20. O L16 perdeu prioridade a pedido do dono (D58) e manteve o número. O L19 foi juntado ao L18, e as cópias do cartão foram para o L25 (D60). Nenhum lote está aprovado para desenvolver; o estado fica no [índice](INDEX.md).

| Lote | Fichas | O que ela ganha | Ganho estimado por ensaio |
|---|---|---|---|
| **[L13](agentic/lotes/L13.md) · Mais rápido, sem defeito e sem susto** | [F43](features/F43.md) a [F50](features/F50.md) e [F75](features/F75.md) | Grava mais rápido, a tela acompanha o controle, avisos certos e defeitos antigos fechados | Espera na gravação: perto de 55 min a menos em 800 fotos, ou 2 h em 2 mil |
| **[L14](agentic/lotes/L14.md) · Escolher e ajustar sem mouse** | [F51](features/F51.md) escolher pelo teclado · [F52](features/F52.md) menos gestos · [F53](features/F53.md) medir o automático | Decide e corrige com poucas teclas. No fim do lote sabemos onde o automático erra | 60 a 70 min |
| **[L15](agentic/lotes/L15.md) · Mais controle com poucos gestos** | [F54](features/F54.md) igualar a sequência · [F56](features/F56.md) contraste, matiz e vibração · [F76](features/F76.md) modelos dela | Corrige cor e rajada sem sair do programa | Sem estimativa própria |
| **À espera da medida · Automático mais perto do gosto dela** | [F55](features/F55.md) acertar poucas fotos · [F57](features/F57.md) estouro e sombras · [F60](features/F60.md) aprender com entregas antigas | Menos fotos para corrigir | O mais incerto; vira lote depois da [F53](features/F53.md) no Windows |
| **[L17](agentic/lotes/L17.md) · Rostos com um clique** | [F58](features/F58.md) luz pelo rosto · [F59](features/F59.md) conferir rostos | Um clique no rosto acerta a luz; olhos e foco em tamanho real | Menos que os 30 min estimados com detector |
| **[L18](agentic/lotes/L18.md) · Rostos sozinhos, ordem e corte** | [F77](features/F77.md) achar os rostos · [F79](features/F79.md) comparar no rosto · [F66](features/F66.md) relógio · [F68](features/F68.md) endireitar por linha | Comparação já no rosto, festa na ordem e corte mais rápido | Sem estimativa própria |
| **À espera de resposta ou medida · Resolução e corte em lote** | [F67](features/F67.md) resolução cheia · [F69](features/F69.md) não cortar cabeça | Foto em tamanho cheio e corte em lote seguro | Depois da [F53](features/F53.md) e da resposta sobre o JPG pequeno |
| **[L26](agentic/lotes/L26.md) · Rápido de verdade no Windows** | [F80](features/F80.md) régua · [F81](features/F81.md) controles · [F82](features/F82.md) zoom · [F83](features/F83.md) cálculo · [F84](features/F84.md) abrir e memória · [F85](features/F85.md) janela · [F86](features/F86.md) gravar | A foto acompanha o dedo e o zoom não trava | Medido em foto sintética: arrasto de 240 para 11 ms, gravação 35% mais rápida |
| **L20 · Luz local e pele** | [F14](features/F14.md) máscaras · [F15](features/F15.md) retoque | Clareia só a criança ou acalma a pele corada | 15 a 20 min |
| **L21 · ISO alto, NEF e impressão** | [F70](features/F70.md) ruído · [F71](features/F71.md) cor fiel | Foto mais limpa sem ela mexer | Qualidade, não tempo |
| **L16 · Vender e atender** | [F61](features/F61.md) à venda na mesma noite · [F62](features/F62.md) pedidos e nomes · [F63](features/F63.md) Photoshop | Fotos no Banlek com o evento quente e pedido atendido sem procurar | 35 min, mais venda |
| **L25 · Do cartão ao arquivo** | [F64](features/F64.md) duas cópias · [F65](features/F65.md) espaço e ensaios | Fotos protegidas desde o cartão e lista de ensaios limpa | Mais segurança que tempo |
| **L22 · Cor criativa e lembranças** | [F16](features/F16.md) curvas e estilos · [F18](features/F18.md) só molduras | Estilo próprio e 10×15 para vender na festa | Venda extra, se ela quiser |
| **L23 · Reconhecer pessoas** | [F42](features/F42.md) | Confere se nenhuma criança ficou de fora | 15 min, com dado sensível |
| **L24 · Outros fotógrafos** | [F72](features/F72.md) distribuir · [F73](features/F73.md) câmeras · [F74](features/F74.md) plataformas | Nada para ela; abre o produto | — |

**Como ler o ganho.** São contas nossas, não medidas: 2 mil fotos tiradas, 800 entregues e segundos poupados por foto. Os números se sobrepõem, **não devem ser somados**, e a diferença entre lotes vizinhos é menor que a incerteza. No L13 a conta usa medida sintética, cerca de 4 s a menos por foto.

### Por que nesta ordem

1. **L13** melhora o que ela já usa todo dia e dá números confiáveis para os próximos.
2. **L14** vem logo depois porque toca todas as fotos e não depende de medida, licença ou autorização de imagem. Só a F53 pede os pares.
3. **L15** pode render mais que o L14 em qualidade, mas é o investimento mais fácil de errar. A medida da F53 ficou presa ao computador Windows, então o lote saiu só com o que ela pede por um gesto; o automático (F55 e F57) espera a medida.
4. **L16** foi para depois do L21 a pedido do dono (D58). Continua sem depender de licença e pode voltar se vender ou atender virar o gargalo.
5. **L17** está fechado. Saiu com o clique dela no lugar do detector, cuja licença não está resolvida. A F60 espera medida e autorização.
6. **L18** começa pelo detector de rosto, pedido urgente do dono (D61): clicar rosto por rosto não serve para 2 mil fotos. F67 e F69 saíram do lote e esperam resposta e medida. Está fechado; a F78 foi retirada (D62) e espera fotos reais.
7. **L20 e L21** rendem menos tempo ou dependem do que sobrar dos anteriores. O Lightroom que ela talvez pague já cobre boa parte do L20.
8. **L25** protege contra a única perda sem volta. Foi para depois do L16 a pedido do dono (D60), supondo que ela já faz duas cópias.
9. **L22 a L24** esperam pedido dela, advogado ou outros fotógrafos.

### O que muda a ordem

| Se descobrirmos que | Então |
|---|---|
| A D7000 ainda grava JPG pequeno | [F67](features/F67.md) entra no próximo lote |
| Ela não tem segunda cópia do cartão, ou já perdeu fotos | L25 sobe para a frente da fila |
| Um ensaio real de 2 mil trava mesmo após o L13 | Resolver isso antes de qualquer lote |
| O tempo dela está em enviar e atender | L16 volta para a frente da fila |
| Ela escolhe as fotos no Lightroom e quer continuar assim | F52 e F53 ficam no L14; F51 e F59 saem da fila |
| A F53 aponta previsão ruim | L15 começa por F54 e F55 |
| A F53 aponta controle que falta | L15 começa por F56 |
| A F53 aponta erro por região | [F14](features/F14.md) sobe para o L15 e F56 encolhe |

A pergunta mais valiosa continua sendo **onde vão as horas dela**. Cronometrar um ensaio por etapa, durante o L13, confirma ou muda tudo a partir do L14.

### Fora dos lotes

| Item | Motivo |
|---|---|
| [F17](features/F17.md) fundo de estúdio | Sem demanda de estúdio |
| [F19](features/F19.md) regras e módulos | A parte útil já está na F10 |
| [F18](features/F18.md) céu, bokeh e overlays | Terreno da Paleta do Bruxo, foto a foto |
| Filtros compilados, placa de vídeo, várias fotos ao mesmo tempo | Só com as condições escritas no [L13](agentic/lotes/L13.md) |
| Avisos estéticos e conferência das fotos que destoam | A F35 retirou a pedido dela. Só voltam se ela pedir |
| Folha de contato em PDF, galeria na nuvem, busca por selfie | O Banlek já faz |
| Outros itens recusados | [Lista com motivos](pesquisa/oportunidades-2026-12.md#9-o-que-não-fazer) |

### Regras da fila

- Um lote por vez. Ao fechar, dez minutos dela com fotos reais antes de abrir o seguinte.
- Cada lote ganha plano técnico e aprovação próprios. Esta tabela não autoriza desenvolver.
- Reconferir a ordem ao fim de cada lote, com o que foi medido.

## Lotes entregues · 20 a 22/12/2026

Concluídos tecnicamente. Os aceites pendentes estão nas fichas e no [índice](INDEX.md).

| Lote | Ordem e resultado utilizável | Como decidir se funcionou |
|---|---|---|
| L06 · Edição diária | [F35](features/F35.md) retirar avisos estéticos → [F29](features/F29.md) Calor → [F32](features/F32.md) pasta ou arquivos com prévia → [F36](features/F36.md) aplicar a todas | Abrir parte de uma pasta, aquecer e aplicar um modelo sem navegar por grupos. Conferir alcance, falhas e Desfazer. |
| [L07A · Preparar a coleta](agentic/lotes/L07A.md) | Somente [F38](features/F38.md): pares e permissões | Validar recepção incremental, permissões e retomada com sintéticos, sem duplicar pares nem alterar fontes. |
| [L07B · Análise retomável](agentic/lotes/L07B.md) | Somente [F39](features/F39.md): PhotoQA nas três ferramentas, após fechar tecnicamente F38 | Interromper e retomar o mesmo lote sintético em outra ferramenta, sem duplicar resultados. |
| L08 · Voltar ao trabalho | [F33](features/F33.md) biblioteca e salvamento → [F34](features/F34.md) cópia, recuperação e espaço | Reiniciar, continuar de onde parou, mover uma pasta e restaurar ajustes sem confundir cópia com salvamento. |
| [L09](agentic/lotes/L09.md) · Qualidade e acabamento | [F30](features/F30.md) Detalhe → [F31](features/F31.md) grupos mais úteis → [F37](features/F37.md) acabamento visual e ícone | Menos correções por 100 fotos sem misturar luzes, pele natural a 100% e comandos encontrados sem ajuda. Esboçar F37 antes de mexer nas telas. |
| [L10](agentic/lotes/L10.md) · Estilo | [F40](features/F40.md) mapear decisões → [F41](features/F41.md) comparar receitas às cegas | Iniciar após L07B e autorização dos dados. Só propor novo padrão com ganho em ensaios inéditos do contexto correspondente. |
| L11 · Aprender com ela | Somente [F09](features/F09.md): aprender o estilo com os ajustes dela | Em ensaios que o programa não viu, menos correções que no automático atual, sem piorar cenas raras; sem histórico, resultado idêntico ao de hoje. |
| [L12](agentic/lotes/L12.md) · Pares reais | Ajuste da [F22](features/F22.md) no contraluz | Erro menor contra as finais dela, sem piorar nenhum ensaio além do limite. Falta o aceite visual. |

F35 substitui a experiência de F24. F30 cobre o painel global de Detalhe. As ferramentas do [L10](agentic/lotes/L10.md) (F40 e F41) estão prontas. O [L12](agentic/lotes/L12.md) mediu os primeiros pares reais; falta a prova cega com ensaios novos, e nenhuma receita foi promovida. O reconhecimento de pessoas saiu do L11 (D34), chegou a ser o L13 e agora é o L23 (D43).

## Histórico da priorização do MVP em 19/12/2026

| Onda | Entrega utilizável | Decisão para seguir |
|---|---|---|
| 1. Fidelidade | F01–F02 (Aceitas). Inventário Nikon NEF/JPG e prova RAW | Obter NEFs reais D7000 + D750 e 1 bloco contínuo inédito de 150–300 fotos |
| 2. Base tonal e grupos | F03–F04 (Em validação). Agrupamento por luz e motor linear base | Confirmar aceite técnico de F03–F04 sabendo que a exposição será ancorada na referência da fotógrafa em F05 |
| 3. MVP utilizável no Windows 11 | **F05 → F06 → F08**. UI guiada em 4 passos (vocabulário Lightroom), referência por grupo, alertas + amostra 10%, exportação Pen Drive/Banlek (sRGB+ICC) e ícone por duplo clique sem terminal | Testar em ensaio real no notebook Windows 11 (i7-9750H, 16 GB, SSD 200 GB). Medir tempo ativo e facilidade de uso sem ajuda técnica |
| 4. Poder se afastar | **F10, F13, F12 e F20**. Presets por cena, perfis prontos (Pen Drive limpo e Banlek), fila noturna com anti-suspensão do Windows e religação de sessão ao mover SSD → HD | Deixar um lote rodar sem supervisão, interromper, retomar, mover pasta do SSD para o HD e conferir pela manhã |
| 5. Sob demanda real | **F07, F11, F14 e F16**. Corte/rotação simples, triagem de rajadas, máscaras/pincel e cor criativa/P&B | Só construir o que a fotógrafa sentir falta depois de usar o MVP em ensaios reais |
| 6. Chegar à máquina dela | **F27**. Instalador único para Windows, repositório público, atualização automática e a lista do que precisa funcionar no Windows 11 | Ela instala sozinha, grava um ensaio real e recebe uma atualização sem ajuda |
| Congeladas (`Hipótese`) | **F15, F17, F18 e F19** (F09 saiu daqui em 21/12/2026, ver L11). Retoque de pele, fundo de estúdio, composições/céu e motor de regras/plugins | Mantidas fora do escopo próximo por relação custo × benefício; regras simples de cena/câmera entram em F10 |

A ordem prioriza colocar o aplicativo funcionando nas mãos da fotógrafa no menor tempo possível. F08 foi desacoplada de F07 para liberar uso no Windows 11 logo após F06.

## Como seria um ensaio de 2 mil fotos

**Antes de sair do computador.** Abrir pelo ícone na Área de Trabalho. Passo 1: escolher a pasta do ensaio no SSD e onde salvar (Pen Drive ou pasta para Banlek). Passo 2: ver a foto típica e as duas mais difíceis de cada grupo de luz, ajustar a referência com os controles familiares do Lightroom e clicar em "Aplicar a este grupo". Antes de iniciar, ver em português claro quantas fotos serão exportadas, quantas já estavam prontas e se há espaço livre no SSD/destino. Sem medição prévia, mostrar "calculando".

**Enquanto ela descansa.** Renderizar as fotos legíveis que a fotógrafa não deixou de fora (D18), pular etapas inaplicáveis e registrar falhas. Não abrir diálogos bloqueantes por arquivo. Ao perder o disco/pen drive de destino, pausar apenas a fila afetada com aviso simples ("Conecte o pen drive novamente para continuar"). Nunca prometer processamento com o computador desligado ou suspenso. Em F12, oferecer impedir suspensão do Windows apenas durante o trabalho e restaurar a preferência ao fim.

**Na volta.** Abrir diretamente as pendências. Exemplo fictício com categorias exclusivas de foto: 1.780 verificadas + 160 para revisão + 45 semelhantes ainda sem escolha + 15 falhas = 2.000. Mostrar primeiro o problema que afeta mais fotos. Oferecer corrigir uma e reaplicar às parecidas após prévia. Repetir só falhas. O número de arquivos gerados em formatos diferentes é outra contagem. Entrega pronta apenas após conferir faltas e destinos.

## Níveis de controle (UI extremamente simples por padrão)

- **Simples (padrão obrigatório)** — três etapas visíveis no topo (`Abrir` → `Editar` → `Gravar`), botões grandes com texto claro, vocabulário do Lightroom (*Exposição, Realces, Sombras, Brancos, Pretos, Temperatura, Preto e Branco*), Desfazer visível e zero jargão técnico. Sem painel avançado aberto.
- **Mais opções (recolhido por padrão)** — alternar original/proposta, ver fotos vizinhas, unir ou dividir grupos, bloquear ajuste de uma foto individual, escolher perfil de saída (Pen Drive limpo, Banlek ou Impressão) e preencher Copyright/Autor.
- **Avançado (Onda 2+, opcional)** — gerenciar presets por cena (F10), limites de cache/fila (F12) e religar pasta movida para o HD (F20). Sempre oferecer "Voltar ao padrão".

## Modelos iniciais para calibrar com a fotógrafa

| Modelo | Base sugerida | Recalcular por foto | Trava e revisão |
|---|---|---|---|
| Palco | WB da captura, redução de ruído por ISO, preservar pretos profundos | Luz no assunto e altas luzes do figurino | Não neutralizar refletores coloridos. Conferir sombras no assunto durante a avaliação |
| Esporte em quadra | Textura e cor moderadas, comparar rajadas | Exposição, reflexos no vidro e nitidez do gesto | Nunca recortar raquete ou bola automaticamente. Movimento pode ser intencional |
| Festa em contraluz | Proteger janela, curva suave, grupo por mudança de luz | Equilíbrio entre sujeito e fundo, flash isolado | Não clarear toda a sala para corrigir uma face. Revisar roupa branca e halos |
| Entrega Pen Drive | JPEG sRGB limpo, sem marca d'água, alta qualidade, data de captura preservada | Orientação | Remover GPS e histórico. Validar escrita sem hard links em FAT32/exFAT |
| Entrega Banlek | JPEG sRGB otimizado para galeria/venda individual, data de captura preservada, Copyright opcional | Orientação e tamanho padrão | Sem marca d'água própria. Conferir cores em sRGB e contagem final |

São propostas próprias. Nenhum pacote de terceiros será copiado. Não gravar valores Adobe diretamente em outro motor.

## Exemplo de receita reutilizável

“Festa em contraluz v1” guarda a política de cada controle. WB começa na captura, textura herda a base aprovada, exposição adapta por imagem e aceita uma compensação relativa, corte exige revisão e pele fica desligada. Para 5507–5509 mostrar as três lado a lado. Se a fotógrafa fixar a exposição da 5507 e depois mudar apenas a textura das três, o bloqueio continua. Desfazer restaura a revisão anterior de cada uma.

Distinguir **preset** (controles e intensidade), **modelo de trabalho** (seleção, preset, revisão e destinos) e **receita da foto** (valores resolvidos para aquele original). Atualizar um preset cria versão nova, sem mudar lotes anteriores. Um preset importado não traz diretórios, identidade de cliente, permissões, executáveis ou aceites.
