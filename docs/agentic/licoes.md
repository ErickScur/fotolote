# Lições que ainda não são automáticas

Só o que muda como se trabalha. O que virou regra, teste ou comando sai daqui. As [retrospectivas antigas](retro/) são arquivo e não fazem parte da leitura de sessão. Teto: 30 linhas.

| Lição | Origem | Aplicar em |
|---|---|---|
| Mostrar cedo: dez minutos com fotos reais ao fim do lote evitaram, quando feitos, retrabalho de fichas inteiras | L04, L05 | Fechamento |
| Seis funções construídas e revisadas foram retiradas por complicar. Perguntar qual é a forma mais simples | L04, L05 | Plano |
| Regra automática de imagem leva número medido contra finais reais, com descoberta e conferência sorteadas antes de medir | L12 | Plano |
| Depois de recalibrar, só vale o resultado em dados ainda não vistos | L09 | Plano |
| Tempo de tela cai mais por consulta do que por servidor: a lista de 200 ensaios foi de 16 s para 0,17 s | L08 | Executor |
| Combinar funções compartilhadas antes de dois executores: arquivos separados ainda quebram por dependência | L10 | Ondas |
| Executor com muitos itens de reparo pula o teste primeiro. Até três por agente | L04, L05 | Reparo |
| Usar o programa de verdade no navegador achou defeito que a suíte não viu em L06, L08, L09 e L11 | Várias | Tela |
| Conserto pode apagar o único sinal que ela tinha: ao corrigir a contagem "0 de 300", sumiu o aviso de gravar de novo. Perguntar o que a tela errada ainda informava | L13 | Reparo |
| Frase que manda fazer algo só entra depois de alguém seguir o conselho e ver que resolve | L13 | Tela |
| Item de defeitos antigos rende mais que o previsto: a F50 pediu quatro frentes e três usos da tela. Dividir em duas fichas | L13 | Plano |
| Ficha dizia que a operação "já existe" e ela não existia: conferir no código, antes do plano, cada frase desse tipo | L14 | Plano |
| Medida que vai decidir algo precisa de revisor atacando o método com casos fabricados: a F53 não enxergava retoque pequeno | L14 | Revisão |
| Tecla que grava precisa de teste com servidor lento, outra tecla no meio e janela fechando: cinco falhas do lote eram de ordem | L14 | Executor |
| Regra de imagem conferida em medida pronta passou e falhou no ensaio criado de verdade, porque o automático muda a foto antes. Provar com `create_session` | L15 | Executor |
| Revisor com cenas fabricadas derrubou duas vezes a medida da F54 (pessoa cruzando, zoom). Pedir no plano as cenas em que nada deve mudar | L15 | Plano |
| Teste que usa um lote, ficha ou versão "que ainda não existe" quebra quando ela nasce: usar número distante | L15 | Executor |
| Procura automática precisa de caso com sósia, em que a resposta certa é "não achei": a procura da F59 acertava 199 de 199 e aceitava outra pessoa quando a certa sumia | L17 | Plano |
| Botão novo no painel: medir no programa real, em 1366×768, o que ele empurra para fora, antes de entregar | L17 | Executor |
| Regra de luz por cena precisa, no plano, da cena parecida em que nada deve mudar: palco e estúdio de fundo preto têm a mesma medida, e isso derrubou a F78 | L18 | Plano |
| Regra de descarte escrita antes, com casos concretos, fez a retirada da F78 ser rápida e sem discussão. Toda ficha que mexe no automático leva uma | L18 | Plano |
| Contrato entre servidor e tela: conferir frase por frase contra a ficha antes de despachar. Faltou o "maior rosto", e custou um reparo | L18 | Ondas |

## Como fechar uma lição

Cada lição de um lote sai com um destino: regra em `regras-executor.md` ou `regras-revisor.md`, passo em skill, teste, ficha, linha aqui, ou descartada com motivo. Lição sem destino não fecha o lote.
