# Paleta do Bruxo — o que automatiza e onde ainda há trabalho

Pesquisa documental de 19/12/2026. O nome oficial é **Paleta do Bruxo**, de Elias Marques. Fontes principais [página da linha 3](https://eliasmarques.com/), [histórico até 3.1.17](https://eliasmarques.com/novidades/), [termos](https://eliasmarques.com/termos/) e [privacidade](https://eliasmarques.com/privacidade/). Trata-se de funcionalidades declaradas pelo fornecedor. Não instalamos o produto, compramos licença ou testamos velocidade e qualidade. O total anunciado de mais de 175 funções não vem acompanhado de uma matriz pública exaustiva por ambiente.

## Uma sessão típica segundo o fabricante

1. No Windows ou Mac, abrir arquivos no programa próprio, enviar pelo menu de edição externa do Lightroom ou partir de imagens abertas no Photoshop. A página cita Photoshop 2020 em diante. O fluxo do Lightroom usa uma tira de imagens e salva de volta no arquivo enviado. Não inferir alteração paramétrica do NEF.
2. Escolher entre trabalhar uma por uma, abrir várias e salvar em conjunto, ou executar uma rodada automática. São três graus de intervenção distintos. Na rodada por pasta, selecionar operações e intensidade, definir destino e formato. O fabricante apresenta JPEG e PSD como saídas.
3. Na pele, experimentar em prévia, inspecionar rostos e aplicar na resolução plena. No lote, acompanhar progresso em segundo plano. Ao fim, distinguir arquivos sem rosto, arquivos sem efeito por falha e interrupções do motor.
4. Acabamentos de estúdio e composições exigem intervenção específica. A autonomia fora dos aplicativos Adobe é explicitamente documentada para pele e abertura de arquivos. A própria página aponta a migração completa como futura. Não assumir paridade entre os três caminhos.

## Matriz funcional

| Família | Controles ou comportamento documentado | Alcance comprovado pela documentação | Tradução para o projeto |
|---|---|---|---|
| Lote | Mesclagem, pele V2, tratamento criativo de cor e nitidez, intensidades separadas | Os quatro aparecem na lista de operações automáticas. Apenas pele tem confirmação explícita nos três ambientes. Não há descrição técnica suficiente da mesclagem para chamá-la de HDR ou fusão de exposições | F10, F12 e F16. Ligar módulos separadamente, explicar cada efeito |
| Pele | Poros, correção de manchas e vermelhidão, luminosidade localizada, calor, volume, grão, barba e suavização regional | Lote e ajuste fino. A intensidade ideal não foi validada | F15, preservar textura, desligado por padrão |
| Pessoas | Múltiplos rostos, controle individual e separação entre rosto e corpo | Ajuste individual disponível. Não está demonstrada transferência de uma pessoa específica entre fotos | F14–F15, sem reconhecer identidades |
| Pincel | Incluir, excluir e apagar efeito, fluxo, dureza, opacidade, diâmetro, máscara visível, desfazer/refazer | Refinamento manual com prévia | F14, guardar intervenção separada da máscara prevista |
| Detalhes faciais | Olhos, dentes, cor e volume labial | Não listados como etapas independentes do lote automático | F15, somente sugestões opcionais de luz e cor, sem remodelar traços |
| Cor | Mais de 150 presets anunciados, proteção de tons de pele e tonalização de sombras e luzes | Cor consta do lote. Não há confirmação de que cada preset seja adaptativo | F10 e F16, separar estilo de correção técnica |
| Fundo de estúdio | Limpeza de sujeira, dobras e suportes. Versões V1/V2, intensidade, grão e refinamento. Assunto separado, fundo editável e original protegido no Photoshop | Limpeza individual. Mudança de cor por camada com ajustes de luminosidade | F17, máscara editável e confirmação por foto |
| Sobreposições | Busca, favoritos, similares, importação própria, aplicação restrita ao fundo, composição em camadas. Luzes, poeira, folhas, neve, bokeh e coleção de Natal | Aplicação por foto. A coleção de 298 elementos natalinos aparece na 3.1.17 | F18, acervo próprio ou licenciado |
| Céu | Galeria, favoritos, comparação, zoom, desfoque e intensidade desde a 3.1.16 | Não incluído entre os quatro módulos de lote | F18, composição manual separada da foto documental |
| Operação | Progresso no Dock ou barra do Windows, cancelamento na preparação, preferências persistentes, atualizações e recuperação de instalação | Acompanhar progresso não demonstra retomada após desligar | F12 e F08, validar recuperação no disco |

Referências para a tabela [descrição de funções](https://eliasmarques.com/) e [mudanças versão por versão](https://eliasmarques.com/novidades/). A [página anterior](https://eliasmarques.com/paleta-do-bruxo-conheca/) e o [manual histórico indexado](https://eliasmarques.com/Paleta%20do%20bruxo.pdf#page=1) ajudam a identificar a origem como painel do Photoshop. Menções antigas a separação de frequências não comprovam o algoritmo atual. O PDF completo não ficou acessível para conferência nesta pesquisa.

## O que as correções de versão ensinam

| Evidência no histórico | Teste a transportar para nosso produto |
|---|---|
| 3.1.0–3.1.3, integração, persistência de configurações e histórico | Reabrir uma sessão com ajustes diferentes por foto. Respeitar quando a pessoa não deseja guardar preferências |
| 3.1.6–3.1.7, limites de imagem e pico de memória | Testar panoramas acima do orçamento e limitar concorrência com base no maior quadro, não na média |
| 3.1.9, foto sem rosto | Tratar uma decoração normalmente, registrar pele como não aplicável |
| 3.1.10, detector indisponível e diretório Windows acentuado | Distinguir falha de detecção de ausência de rosto. Listar afetadas e repetir só o módulo pendente |
| 3.1.11–3.1.16, segundo plano, desconexões e operações lentas | Simular um arquivo lento, dependência ausente e cancelamento antes da primeira renderização. Não deixar o lote inteiro expirar por prazo global |

## Dependências e privacidade

Os [termos](https://eliasmarques.com/termos/) descrevem assinatura anual, até duas máquinas simultâneas, garantia de sete dias e validação de acesso pela internet. A [página comercial](https://eliasmarques.com/) anuncia ausência de cobrança por imagem. Promoções não entram na decisão técnica.

A [política de privacidade](https://eliasmarques.com/privacidade/) declara processamento das fotos no computador. Há uma nuance importante no [histórico 3.1.14](https://eliasmarques.com/novidades/). Quando a seleção de assunto falha, o software pode alterar a preferência do Photoshop para processamento em nuvem. Isso envolve o caminho integrado da Adobe. Não prova que o fornecedor da Paleta recebe fotos. Para nosso projeto, nenhuma falha deve acionar envio externo.

## O que ainda precisa de demonstração

Não encontrei confirmação suficiente de revelação nativa em lote dos NEFs D7000/D750, agrupamento por iluminação, correção adaptativa de exposição entre quadros, perfil óptico, nivelamento, triagem de rajadas, exportação ICC simultânea ou retomada idempotente de 2 mil arquivos. Ausência de documentação não demonstra ausência da função. São os pontos a verificar numa demonstração, antes de concluir se a Paleta cobre a madrugada inteira.

**Decisão de produto** — absorver o controle por operação, a distinção entre automático e individual e o tratamento claro de falhas. A prioridade da amostra é acertar luz, cor e consistência. Só duas finais têm indicador de retoque localizado e ele não identifica retoque de pele. Medir demanda real antes de priorizar cosmética.

## Verificação de compatibilidade e tutoriais

Os [termos, seção 6](https://eliasmarques.com/termos/) e o [suporte oficial](https://eliasmarques.com/suporte/) resolvem a ambiguidade da apresentação comercial. A autonomia cobre pele. **As demais funções ainda dependem do Photoshop**. O suporte cita Windows 10+, macOS 12+, 8 GB de RAM, vídeo integrado ou dedicado de nível médio e Photoshop 2020+. Os termos especificam Lightroom Classic. São requisitos declarados da Paleta, sem garantia de desempenho em um lote completo e sem vínculo com os requisitos do nosso editor.

Roteiro para demonstração com a fotógrafa

1. Assistir à [apresentação 3.1 de 2min18s](https://eliasmarques.com/tutoriais/). A página também identifica as aulas antigas. Perguntar qual etapa despertou interesse e cronometrar como ela a faz hoje.
2. Conferir o [tutorial de limpeza de fundo](https://eliasmarques.com/tutoriais/limpar-fundo/). Procurar perda de sombra, acessórios removidos, falhas no cabelo, expansão de bordas e necessidade de pincel. Registrar tempo até corrigir cada defeito.
3. Numa avaliação autorizada com cópias, fechar o Photoshop e testar a mesma pasta com retrato, grupo, esporte e decoração. Anotar quais controles ficaram disponíveis, qual formato entrou e qual saiu. Repetir com o Photoshop somente se ela já o utiliza. Comparar com o tempo da tarefa completa, inclusive voltar ao catálogo e conferir os arquivos.
