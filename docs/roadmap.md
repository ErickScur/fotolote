# Roadmap orientado ao tempo da fotógrafa

[Estado e dependências](INDEX.md) · [Pesquisa](pesquisa/comparativo.md) · [Validação](qa/protocolo.md)

A métrica principal é o tempo ativo entre inserir o cartão e terminar uma entrega conferida. Separar tempo de trabalho, espera que impede seguir e processamento que pode continuar enquanto ela descansa. Um recurso que economiza dez segundos em 600 fotos evita 100 minutos de trabalho se não criar retrabalho equivalente. É uma simulação, não uma previsão.

## Ordem recomendada

| Onda | Entrega utilizável | Decisão para seguir |
|---|---|---|
| 1. Fidelidade | F01–F02, inventário e motor RAW | O 3313 abre, as cores têm gestão de perfil e a fotógrafa reconhece uma base útil. Obter também NEFs D7000 e luz difícil |
| 2. Editar por exceção | F03–F06, depois F10. Grupos, referência, revisão, exportação básica e presets | Comparar uma sequência com a rotina manual. Descobrir quantas vezes precisou abrir uma foto individual |
| 3. Poder se afastar | F12 e F13. Fila recuperável e várias saídas. F11 pode avançar em paralelo se a seleção consumir muito tempo | Deixar um lote pequeno sem intervenção, interromper, retomar e conferir pela manhã. Nenhuma aprovação implícita |
| 4. Uso recorrente | F07, F08 e F20. Geometria revisável, piloto de 2 mil no Windows e restauração de sessões | Conferir originais, tempo completo, erros silenciosos, repetição de trabalhos e recuperação em outra pasta |
| 5. Edição localizada | F14, F16, depois F15 e F17 conforme demanda. Luz seletiva, estilo, pele e estúdio | Provar vantagem sobre controles globais e nenhuma perda de detalhes importantes na amostra revisada |
| 6. Expansão opcional | F19 para regras avançadas, F18 para composições e F09 para aprendizado local autorizado | Ativar só módulos úteis à rotina. Aprendizado deve superar o melhor preset já disponível |

A ordem é uma recomendação de prioridade. Dependências técnicas estão no índice. As extensões não bloqueiam o piloto tonal. Se a seleção já chega pronta, pular F11. Se ela nunca trabalha com fundo infinito, adiar F17. Se a maioria dos minutos estiver na exportação, antecipar F13 depois de F06.

## Como seria um ensaio de 2 mil fotos

**Antes de sair do computador.** Escolher origem, destino e um modelo de trabalho. Exibir exemplos de cada condição de luz com a foto típica e as duas mais difíceis. A fotógrafa pode corrigir uma e marcar quais controles valem para o grupo. Antes de iniciar, mostrar quantas serão processadas, poupadas por já estarem prontas ou separadas para revisão. Disponibilizar estimativa baseada na máquina, intervalo de duração e espaço livre. Sem medição, mostrar “calculando”.

**Enquanto ela descansa.** Analisar e gerar prévias das incertas, renderizar só versões aprovadas para entrega, pular etapas inaplicáveis e registrar falhas. Não abrir diálogos bloqueantes por arquivo. Ao perder o disco de destino, pausar apenas a fila afetada. Nunca prometer processamento com o computador desligado ou suspenso. Oferecer impedir suspensão apenas durante o trabalho e restaurar a preferência ao fim.

**Na volta.** Abrir diretamente as pendências. Exemplo fictício com categorias exclusivas de foto: 1.780 verificadas + 160 para revisão + 45 semelhantes ainda sem escolha + 15 falhas = 2.000. Mostrar primeiro o problema que afeta mais fotos. Oferecer corrigir uma e reaplicar às parecidas após prévia. Repetir só falhas. O número de arquivos gerados em formatos diferentes é outra contagem. Entrega pronta apenas após conferir faltas e destinos.

## Três níveis de controle

- **Rápido** — modelo de trabalho, intensidade, exemplos por grupo, revisar e iniciar. Sem painel avançado obrigatório.
- **Ajustar** — alternar original e proposta, comparar vizinhas, bloquear controles, desfazer lote, editar uma máscara e escolher a extensão da mudança.
- **Avançado** — versionar presets, compor condições, ordenar módulos compatíveis, escolher limites de memória e criar saídas. Sempre oferecer restauração dos padrões e simulação sem escrever.

## Biblioteca inicial para calibrar com a fotógrafa

| Modelo | Base sugerida | Recalcular por foto | Trava e revisão |
|---|---|---|---|
| Palco | WB da captura, redução de ruído por ISO, preservar pretos profundos | Luz no assunto e altas luzes do figurino | Não neutralizar refletores coloridos. Alertar rostos sem detalhe |
| Esporte em quadra | Textura e cor moderadas, comparar rajadas | Exposição, reflexos no vidro e nitidez do gesto | Nunca recortar raquete ou bola automaticamente. Movimento pode ser intencional |
| Festa em contraluz | Proteger janela, curva suave, grupo por mudança de luz | Equilíbrio entre sujeito e fundo, flash isolado | Não clarear toda a sala para corrigir uma face. Revisar roupa branca e halos |
| Retrato de estúdio | Fundo e pessoa em máscaras separadas, opção de pele desligada | Contorno, sombra de contato, textura | Sem remover adereços. Mostrar cabelo a 100% |
| Provas e entrega | Seleção aprovada, nomes ordenados e versões de saída | Orientação e ajuste de tamanho | Prova com marca opcional separada da entrega limpa. Confirmar ICC do laboratório |

São propostas próprias. Nenhum pacote de terceiros será copiado. Não gravar valores Adobe diretamente em outro motor.

## Exemplo de receita reutilizável

“Festa em contraluz v1” guarda a política de cada controle. WB começa na captura, textura herda a base aprovada, exposição adapta por imagem e aceita uma compensação relativa, corte exige revisão e pele fica desligada. Para 5507–5509 mostrar as três lado a lado. Se a fotógrafa fixar a exposição da 5507 e depois mudar apenas a textura das três, o bloqueio continua. Desfazer restaura a revisão anterior de cada uma.

Distinguir **preset** (controles e intensidade), **modelo de trabalho** (seleção, preset, revisão e destinos) e **receita da foto** (valores resolvidos para aquele original). Atualizar um preset cria versão nova, sem mudar lotes anteriores. Um preset importado não traz diretórios, identidade de cliente, permissões, executáveis ou aceites.
