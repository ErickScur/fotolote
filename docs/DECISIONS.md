# Decisões vivas

Uma linha por decisão. Motivo, evidência e condição de revisão estão no [histórico integral](decisoes-historico.md), que também lista o que foi superado (inclusive D04, por D12). Mudança entra como nova linha aqui e detalhe lá, sem reusar ID. "Aprovada com o lote" não é aprovação separada. "Proposta" não é aprovação, mesmo quando já praticada.

| ID | Decisão | Estado |
|---|---|---|
| D01 | App independente, Windows e macOS (o "começar com script" cedeu à D11) | Requisito |
| D02 | Local; originais imutáveis; receitas versionadas fora da origem. Já praticada | Proposta |
| D03 | Base por grupo de luz e exceções por foto. Já praticada | Proposta |
| D05 | Geometria revisável, P&B optativo, nada de conteúdo removido sozinho. Já praticada | Proposta |
| D06 | Termina no app, em JPEG; Lightroom não é obrigatório | Aprovada |
| D07 | Separar preset, modelo de trabalho e receita individual. Já praticada | Proposta |
| D08 | Fila recuperável e várias saídas antes de cosmética. Já praticada (F12, F13) | Proposta |
| D09 | Módulos declarativos locais, sem código importado nem nuvem automática | Proposta |
| D10 | Pele, fundo e composição opcionais, reversíveis, fora da entrega automática | Proposta |
| D11 | Web local em `127.0.0.1`, sem framework, Edge em modo app; simples e sem jargão | Aprovada |
| D12 | Motor `rawpy` + `tone.py`, prévia proxy, grupo ancorado na referência | Aprovada |
| D13 | JPEG sRGB com ICC, Adobe RGB opcional; sem GPS nem histórico; data e autoria | Aprovada |
| D14 | Alvo: notebook Windows 11, 16 GB; FAT32/exFAT sem `os.link`; CPU como base | Aprovada |
| D15 | Uso só dela, rota curta; F15, F17–F19 como Hipótese (F09 saiu pela D24) | Aprovada |
| D16 | Detector facial local só com a caixa do rosto. Interface no código, sem OpenCV nem modelo | Proposta |
| D17 | Instalador único, repo público; única rede: atualização pela Release, desligável | Aprovada |
| D18 | Sem aprovação: grava toda foto legível não deixada de fora | Aprovada |
| D19 | Gravação automática funde ajustes seguidos e apaga revisões intermediárias | Aceita como exceção |
| D20 | Par NEF+JPG (nome, modelo, data) é uma foto mesmo sem número de série; usa o JPG | Aprovada |
| D-P1 | Paralelismo por threads, não processos | Aprovada |
| D-P2 | Uma leitura por arquivo ao abrir; 2 leitores de disco, até 6 de CPU | Aprovada |
| D-P3 | NEF validado só pelo cabeçalho; JPG pela miniatura decodificada | Aprovada |
| D-P4 | O arquivo não usado do par não é lido nem tem SHA-256 | Aprovada |
| D-P5 | Prévia confia em caminho, tamanho e data; a gravação confere o SHA-256 | Aceita com limite |
| D-P6 | Miniatura linear reduzida, diferença de até ~0,01 EV aceita | Aprovada |
| D21 | Biblioteca no mesmo banco; "Salvo" gravado por gatilho na transação | Aprovada com o lote |
| D22 | Abre na lista de ensaios, sem ler fotos | Aprovada com o lote |
| D23 | Ao reabrir, mesmo tamanho e data não relê (limite da D-P5) | Aceita com limite |
| D24 | Aprender local com as correções dela; sem envio, sem tela para apagar ou voltar perfil | Aprovada |
| D25 | Trabalho longo que cria algo nasce oculto ou temporário até estar conferido | Aprovada com o lote |
| D26 | Detalhe manual é bloco opcional da receita; motor não muda de versão | Aprovada com o lote |
| D27 | Detalhe só aparece a 100%; programa antigo o ignora | Aceita com limite |
| D28 | Divisão automática de grupos não muda; juntar só a pedido, com prévia e Desfazer | Aprovada com o lote |
| D29 | Divisão manual é reconhecida por começar onde o programa não dividiria | Aceita com limite |
| D30 | Grupos recolhíveis, abertos, até comparar os [esboços](esbocos/) com ela | Provisória |
| D31 | QA identifica o motor pelo hash do código que decide o resultado | Aprovada com o lote |
| D32 | QA não grava relatórios agregados | Aprovada com o lote |
| D33 | Reserva aberta não serve a outra prova; revogação impede promover receita | Aprovada com o lote |
| D34 | L11 só estilo; reconhecer pessoas vai para a F42 | Aprovada |
| D35 | Modelo em camadas com porta de apoio | Aprovada com o lote |
| D36 | Cena externa ou suave inédita, de gosto oposto, ainda pode piorar | Aceita com limite |
| D37 | Aprende contra a edição que ela viu | Aprovada com o lote |
| D38 | Oferta não toca foto aberta, ajustada, copiada, com modelo, fora ou gravada | Aprovada com o lote |
| D39 | `learning.py` fora da assinatura do QA | Aprovada com o lote |
| D40 | Banco no esquema 12 (hoje 13, D45); o aprendizado em fundo não cria nem migra | Aprovada com o lote |
| D41 | Contraluz sem alvo mais claro nem sombra extra (L12) | Aceita com limite |
| D42 | Calor, Pretos e sombras gerais não mudam no automático; ficam para o aprendizado | Aprovada com o lote |
| D43 | L13 é o próximo (não autoriza desenvolver); F42 vai para o L23 | Aprovada |
| D44 | [Ordem de L14 a L24](roadmap.md) por ganho estimado, não medido | Proposta |
| D45 | Banco no esquema 13 (`entry_notices`), único do L13 | Aprovada com o lote |
| D46 | A versão da revelação do NEF é separada da do JPG: mudar uma não devolve a outra a "a gravar" | Aprovada com o lote |
| D47 | Parecidas: sem diferença clara, sem sugestão; confirmar vale como escolha dela | Aprovada com o lote |
| D48 | Miniaturas ficam em precisão inteira; a meia precisão reprovou | Aceita com limite |
| D49 | Arquivo vazio na entrega só é retirado com identidade confirmada; na dúvida, avisa o nome | Tomada na execução |
| D50 | Gravação pausada de uma passada anterior só informa: não entra em Continuar nem trava a nova | Tomada na execução |
| D51 | Parecidas são preparadas com uma leitura por vez | Tomada na execução |
| D52 | X tira e avança; sem X, a foto vai; não existe "ainda não decidi" | Aprovada com o lote |
| D53 | Somar inclui "Só esta foto"; copiar e adaptar preservam | Aprovada com o lote |
| D54 | O L15 é decidido pelas regras da [F53](features/F53.md), escritas antes de medir | Aprovada com o lote; a D55 limita ao automático |
| D55 | O L15 abre sem a medida e só com ações pedidas por ela; o automático (F55 e F57) segue esperando a F53 | Aprovada com o lote |
| D56 | Contraste, Matiz e Vibração são manuais e ficam fora do aprendizado até o próximo treino | Aprovada com o lote |
| D57 | Palco e Festa em contraluz não mexem em Realces | Aprovada com o lote |
| D58 | O L16 vai para depois do L21; o próximo lote é o L17 | Aprovada pelo dono em 25/12/2026 |
| D59 | Rosto por clique dela, sem detector; a F60 espera medida e autorização | Aprovada com o lote |
| D60 | O L19 entra no L18; F64 e F65 vão para o L25, depois do L16 | Aprovada pelo dono em 26/12/2026 |
| D61 | Detector de rosto autorizado (OpenCV e YuNet) e primeiro do L18; substitui a D59 na parte do clique | Aprovada pelo dono em 26/12/2026 |
| D62 | A luz automática pelos rostos (F78) saiu do L18 pela regra de descarte; palco e contraluz seguem com o clique | Aprovada com o lote |
| D63 | Nitidez nas parecidas: cada foto mede o próprio rosto, sem união das caixas; com região herdada não há sugestão | Decisão da execução, a confirmar |
| D64 | Lote intermediário de desempenho no Windows ([L26](agentic/lotes/L26.md)) antes do L20; substitui a condição do L13 para filtros compilados e placa de vídeo | Ordem pedida pelo dono em 27/12/2026 |

## Perguntas abertas

Com a fotógrafa:

- Ela fotografa sempre RAW+JPG ou só RAW?
- O Adobe RGB das finais foi intencional (laboratório) ou padrão do Lightroom?
- Amostra real local: 30–50 NEF D7000 (palco, ISO alto), 30–50 NEF D750 (quadra, contraluz) e um bloco inédito de 150–300 NEF seguidos com 2–3 mudanças de luz.
- Tempo ativo de um lote típico hoje, e o que ela nunca quer automático.
- Grupos recolhíveis: qual dos dois esboços (D30)?

Do projeto:

- Retenção e descarte das cópias privadas (D02).
- Cronometrar um ensaio por etapa, o que pode mudar a ordem da D44.
