# Roadmap orientado ao tempo da fotógrafa

[Estado e dependências](INDEX.md) · [Pesquisa](pesquisa/comparativo.md) · [Validação](qa/protocolo.md)

A métrica principal é o tempo ativo entre inserir o cartão e terminar uma entrega conferida. Separar tempo de trabalho, espera que impede seguir e processamento que pode continuar enquanto ela descansa. Um recurso que economiza dez segundos em 600 fotos evita 100 minutos de trabalho se não criar retrabalho equivalente. É uma simulação, não uma previsão.

## Próximas entregas propostas · 20/12/2026

O MVP foi aprovado e já está em uso. A prioridade agora é reduzir o trabalho repetido e preservar o que a fotógrafa já editou. As fichas numeram o escopo. A tabela sugere a ordem de execução. [Plano dos lotes e coleta](agentic/lotes/L06.md).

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
| L13 · Reconhecer pessoas | Somente [F42](features/F42.md) | Definir antes o uso, o cuidado com os dados de rosto e o modelo. Não confundir pessoas. |

F35 substitui a experiência de F24 quando entregue. Falhas operacionais continuam visíveis. F30 cobre o painel global de Detalhe. Máscaras e retoque localizado continuam nas trilhas F14 e F15. O aprendizado (F09) está no lote L11. F38–F41 preparam evidência para decidir se vale treinar. L06 e L07A foram concluídos tecnicamente; estados e limites estão nas fichas e no índice. Em 21/12/2026, a pessoa responsável dividiu L07 em L07A (F38) e L07B (F39), uma feature por vez, preservando a numeração L08–L10. L07A entregou recepção privada validada com sintéticos; não houve coleta real. L07B e [L08](agentic/lotes/L08.md) também foram concluídos tecnicamente. O [L09](agentic/lotes/L09.md) foi concluído tecnicamente em 22/12/2026, com F30 antes de F31 a pedido da pessoa responsável; grupos mais amplos entraram como opção, não como padrão. As ferramentas do [L10](agentic/lotes/L10.md) (F40 e F41) estão prontas só com dados sintéticos e já integradas ao L09. Falta separar pares reais, medir e fazer a prova cega; nenhuma receita foi promovida. Em 22/12/2026 o L11 ficou só com o estilo e o reconhecimento de pessoas passou para outro lote, hoje o L13 (D34). O L11 foi concluído tecnicamente em 22/12/2026 e aguarda o uso real; o L13 permanece proposto.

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
