# O que vale aproveitar em outras ferramentas

Pesquisa pública em 19/12/2026. Fontes dos fornecedores e manuais, sem testes comparativos de desempenho. A tabela compara tarefas bem delimitadas. Uma integração de terceiros citada aqui não vira dependência do projeto.

| Referência | O que estudar | Limite ou cuidado | Destino |
|---|---|---|---|
| [Paleta do Bruxo](paleta-do-bruxo.md) | Lote por módulos e intensidade, prévia de pele e refinamento | Autonomia parcial fora do Photoshop | F10, F12, F15 |
| [Aftershoot](https://support.aftershoot.com/en/articles/6673181-culling-editing-workflow-with-aftershoot) e [edição local](https://aftershoot.com/edit/) | Triagem assistida ou automática, perfil de edição e continuidade entre etapas. Opera offline após preparar os perfis | Testar a máquina real, sobretudo prévias e retoque em vídeo integrado | F11, F08, F09 |
| [Narrative](https://narrative.so/faq) e [modo offline](https://help.narrative.so/en/articles/7337406-can-i-use-narrative-offline) | Cenas semelhantes, avaliação de olhos e foco, escolha humana | Fluxo depende de outro editor para JPEG final. Há revalidação de login | F11 e F05, comparar rostos sem abrir fotos uma a uma |
| [Imagen](https://support.imagen-ai.com/hc/en-us/articles/6402140274065-Edit-with-Imagen-and-get-started) e [perfis pessoais](https://support.imagen-ai.com/hc/en-us/articles/6069711141009-What-is-a-Personal-AI-Profile) | Distingue perfis prontos e pessoais. Para o perfil pessoal documenta pelo menos 2 mil edições coerentes | Fluxo em nuvem. O perfil pessoal não aprende cortes, máscaras ou remoção de objetos. O volume do fornecedor não é requisito nosso | F09, validar por domínio e separar estilo da composição |
| [Evoto](https://www.evoto.ai/features/ai-culling/) e [sincronização de presets](https://support.evoto.ai/save-time-with-batch-style-matching-sync-presets-in-evoto/) | Semelhantes, alertas técnicos, sincronização seletiva e estilos | Nem toda edição por pessoa é transferível. Não presumir operação offline de todos os recursos | F10, F11, F14 |
| [Lightroom Classic](https://helpx.adobe.com/lightroom-classic/desktop/organize-photos-in-lightroom-classic/assisted-culling.html) e [máscaras](https://helpx.adobe.com/ph_fil/lightroom-classic/desktop/process-and-develop-photos/masking.html) | Avaliar critérios de seleção, revisar classificações e aplicar ações coletivas. Isolar regiões | Uma pessoa de olhos fechados pode estar dançando. Classificação exige contexto | F11, F14 |
| [Nikon NX Studio](https://www.nikonimglib.com/nxstdo/onlinehelp/en/save_76.html) e [Picture Controls](https://www.nikonimglib.com/nxstdo/onlinehelp/en/the_picture_controls_tool_22.html) | Referência visual para NEF e ajustes em arquivos auxiliares | Renomear sem preservar vínculo pode perder ajustes. Não supor compatibilidade entre arquivos de receita | F01, F02 e F20 |
| [RawTherapee](https://rawpedia.pixls.us/dynamic_processing_profiles/) | Regras combinam metadados de câmera, lente, ISO e obturador com perfis parciais | EXIF sozinho não distingue o efeito desejado no palco e na janela | F10, F19 |
| [digiKam](https://docs.digikam.org/en/batch_queue/bqm_workflow.html) | Salvar sequência de ferramentas e configurações de fila entre sessões | Destino e parâmetros reutilizados precisam de prévia para evitar entregar na pasta de outro cliente | F12, F13, F19 |

## Oportunidade específica no acervo

**Pergunta** — se a fotógrafa editar uma base por ambiente, quais controles parecem seguros para compartilhar? Usamos os valores reais de [ajustes.csv](../analise/ajustes.csv). Dentro de cada grupo retiramos uma foto, calculamos a mediana das demais e comparamos com o valor registrado naquela foto. A alternativa global usa a mediana das outras 21. Empate entre dois valores centrais usa a média. Erro é a média das diferenças absolutas, na unidade de cada controle.

Grupos manuais do [levantamento](../analise/README.md) com 5, 5, 5, 3 e 4 imagens respectivamente. Palco 3179–3197, quadra 3313–3441, sequência 5396–5473, contraluz 5507–5509 e sequência 5657–5660. Excluídas 5592 e 5599 por não formarem uma série homogênea demonstrada. A 3429 entra pelos parâmetros registrados, mesmo monocromática.

| Controle | Coincidência exata com a mediana do grupo | Erro por grupo | Erro global |
|---|---:|---:|---:|
| Exposição em EV | 3/22 | 0,441 | 0,555 |
| Realces | 20/22 | 2,77 | 19,41 |
| Sombras | 18/22 | 2,23 | 16,82 |
| Brancos | 21/22 | 0,77 | 0,77 |
| Pretos | 7/22 | 9,84 | 9,86 |
| Textura | 22/22 | 0 | 5,45 |
| Claridade | 17/22 | 3,98 | 9,95 |
| Vibração | 22/22 | 0 | 5,05 |
| Nitidez | 22/22 | 0 | 2,95 |
| Redução de ruído de luminância | 22/22 | 0 | 6,09 |

**Como usar** — começar com textura, vibração e detalhe em uma base compartilhada. Sugerir realces e sombras com verificação de extremos. Estimar exposição e ponto preto por foto. Em 5396, a mediana do restante do grupo daria −40 de realces e a fotógrafa usou −100. A diferença de 60 pontos explica por que até um controle muito repetido precisa de exceções.

**Limite** — os grupos foram escolhidos após ver as edições. O experimento conhece as outras finais, o que falta num ensaio novo. Valores repetidos podem ser padrões do revelador. Contar coincidências de controles não mede satisfação, acurácia visual ou tempo poupado. A próxima prova deve usar apenas uma referência escolhida pela fotógrafa e originais inéditos, com fronteiras de grupo inferidas sem acesso às finais.
