# Mapa do código

Para as linhas atuais de uma região: `uv run --frozen python -m harness mapa ARQUIVO [--busca TERMO]`. **Ninguém lê inteiros** `session.py`, `web.py`, `export.py` nem testes com mais de 2 mil linhas: ache pela âncora e leia só a faixa. Regras de produto: [produto](produto.md). Pesquisa e relato antigo: [histórico](pesquisa/arquitetura-2026-12.md).

Três pacotes: `fotolote/` (produto), `photoqa/` (QA sobre referências privadas) e `harness/` (lotes e verificação). Tela em `fotolote/static/`, sem build.

## Camadas

Cada uma depende das de cima na lista (as mais puras).

1. Puro: `tone`, `detail`, `geometry`, `stacks`, `even`, `closeup`, `color`, `autoadjust`, `presets`, `learning`
2. Leitura e medida: `inventory`, `opening`, `features`, `selection`, `groups`, `develop`
3. Persistência e saída: `session`, `learnstore`, `preview`, `export`, `archive`, `queue`
4. Fundo: `learner`, `regroup`, `power`, `update`
5. Borda: `web`, `launcher`, `__main_app__`, `static/`

Ciclos contidos por import dentro de função: `preview` → `export` (que importa `preview`); `archive` → `export` → `session` → `archive`. Não promova esses imports ao topo.

## Módulos

Teste: `tests/test_<módulo>.py`, salvo indicação.

| `fotolote/` | Faz | Entradas principais | Teste |
|---|---|---|---|
| `__main__`, `__main_app__` | CLI do inventário; entrada do executável | `main`, `run` | `inventory_cli`, `f27_launcher` |
| `alerts` | Medidas por foto e rostos (OpenCV e YuNet, modelo em `fotolote/modelos/`); caixas na foto como aparece | `YuNetFaceDetector`, `find_faces`, `faces_as_shown`, `evaluate_alerts` | |
| `applog`, `diagnostics` | Log e pacote sem dados privados | `log_event`, `sanitize`, `build_package` | |
| `archive` | Religar pasta, cópia e restauração | `RelinkManager`, `RestoreManager` | |
| `autoadjust` | Adaptar foto à referência | `adapt`, `solve_exposure` | |
| `color`, `develop` | Cor, carga linear, prévias | `load_linear`, `reduce`, `render` | `develop` |
| `detail`, `geometry` | Nitidez e ruído; giro e corte | `detail.run`, `geometry.apply` | `detail`, `geometry`, `crop_tool` |
| `engines`, `experiment`, `gallery` | Prova de motores (legado) | `experiment.run` | `experiment`, `gallery` |
| `export` | JPEG final, retomável e seguro | `run_export`, `run_export_multi`, `summarize` | `export`, `export_cli` |
| `features` | Medidas na miniatura linear | `linear_thumbnail`, `measure`, `subject` | |
| `folderpicker`, `frozen` | Diálogo nativo; caminhos no executável | `pick_folder`, `static_dir` | |
| `groups`, `regroup` | Grupos de luz; juntar parecidos; relógio das câmeras | `build`, `join_similar`, `clock`, `RegroupManager` | |
| `inventory`, `opening`, `selection` | Manifesto, leitura única, escolha de arquivos | `scan`, `gather`, `SelectionManager` | `selection` em `f32` |
| `launcher` | Instância única, pasta de dados, janela | `main`, `acquire_lock` | |
| `learning`, `learnstore`, `learner` | Modelo, exemplos e perfis, thread | `fit`, `personalize`, `train`, `Learner` | também `learning_use` |
| `loadtest`, `selftest` | Carga sintética; `--selftest` | `run` | `selftest` em `f27_launcher` |
| `power`, `update` | Impedir suspensão; atualização | `KeepAwake`, `Updater` | |
| `presets` | Modelos prontos | `validate`, `resolve`, `import_document` | |
| `preview` | Cache de miniatura, prévia e detalhe | `ProxyCache`, `validate_outside_source` | |
| `queue` | Fila de gravação | `QueueStore`, `QueueRunner` | |
| `session` | SQLite: receitas, Desfazer, lote, biblioteca | `create_session`, `load_session`, `ReviewSession` | `session`, `library` |
| `even` | Igualar luz e calor de uma rajada: sequências, degrau na captura, medida do quadro por blocos | `sequences`, `targets` | `f54_igualar` |
| `closeup` | Ver de perto: achar o mesmo detalhe em outra foto, com ida e volta; ponto entre tela e original; rostos em ordem | `find`, `relocate`, `face_points` | `f59_perto` |
| `stacks` | Fotos parecidas | `build`, `sharpness` | |
| `tone` | Proposta e aplicação de tom e cor | `propose`, `fit`, `resolve`, `apply` | |
| `web` | HTTP local | `create_server`, `ExportManager`, `OpenJobManager` | |
| `rapido` | Cálculo rápido só para a tela, a até 1 nível do exato; gravação e aprendizado nunca usam | `render` | `f83_calculo` |
| `vez` | Quem trabalha ao fundo espera a tela sossegar | `marcar`, `ativa`, `esperar` | `f84_abertura` |
| `raw` | Worker RAW isolado, sem importador | `render_raw` | |

| `photoqa/` e `harness/` | Faz |
|---|---|
| `__main__`, `core`, `adapter` | CLI JSON, checagens (`core` também serve a `export`), métricas |
| `engine` | Adaptador somente leitura do motor e sua assinatura |
| `batch`, `pairing`, `style`, `trial`, `ladder` | Lote, pares, mapa de estilo, prova cega, degraus do erro do automático |
| `reference_intake`, `reference_storage` | Recepção privada com diário de posse |
| `harness.__main__`, `catalog`, `lots`, `outline`, `gate` | Comandos; índice, links e skills; plano de lote; mapa de símbolos; verificação em fatias |

Tela: `tests/review_ui.test.cjs` (Node, um DOM falso `harness()`).

## Âncoras nos arquivos grandes

`session.py` (região → texto para `--busca` ou `grep -n`):

- Esquema: `SCHEMA_VERSION = `; migrações e banco: `def _step_v`, `MIGRATIONS`, `def _open_db`
- Estado: `def _build_state`; aprendizado aberto: `def adaptation_`
- Adaptar à referência: `(F21)`; deixar fora: `F26-BEGIN`; refazer: `F22: redo`
- Visão geral: `overview listing`; gravação de uma foto: `one photo: save`; alertas: `alerts of one photo`
- Lote: `apply to a selection`, `F36-BEGIN`; igualar: `IGUALAR-BEGIN`; falhas: `read failures again`
- Pilhas: `F11: stacks`, `class StackManager`; `def merge_groups`, `def undo`
- Modelos: `ready-made models`; corte: `straighten and crop`; fila no banco: `export (F06)`
- Criação: `def create_session`, `def _automatic_proposals`; biblioteca: `def list_library`

`static/js/NN-assunto.js`: partes de um só IIFE com estado compartilhado, juntadas em ordem por `web.static_asset` (nenhuma parte roda sozinha; parte nova entra em `SCREEN_PARTS`). Regiões são `NOME-BEGIN/END`:

- Aprendizado `F09-`; salvo `F33-BEGIN: whether`; tira `FILMSTRIP-UI`; bancada `BENCH-UI`
- Gravação automática `AUTOSAVE-UI`; visão geral `OVERVIEW-UI`; falhas `F35-`
- Gravar `EXPORT-UI`; fila `QUEUE-UI`; religar e cópia `RELINK-UI`, `F34-`
- Parecidas `STACKS-UI`; biblioteca `F33-BEGIN: "Seus`; seletor `F32-`; aplicar `F36-`, `F21-UI`
- Modelos `PRESETS-SIMPLE`; corte `CROP-UI`; juntar `F31-`; detalhe `DETALHE-`
- Foco `FOCUS-UI`; atualização `UPDATE-UI`; presença `PRESENCA`; partida `libStart`
- Escolher por teclado: `walkFrom` em `js/20`; ajuste por tecla e barra de somar: `js/86`; modelos dela: `js/70`; conta-gotas e luz pelo rosto: `PICKS` e `whiteAsk` em `js/68`; ver de perto: `nearAsk` e `nextFace` em `js/56`; relógio: `RELOGIO` em `js/36`; aviso dos rostos: `FACES-NOTICE` em `js/32`
- Placa de vídeo: `js/18` é o motor WebGL2: durante o arrasto, desenha num canvas fora da página e copia para `#canvas-after` no tamanho da tela; a base vem da rota `base`. Quem decide entre placa e servidor é `js/16`
- Sem marca: `function requestServer`, `function scheduleDraftPreview`, `function setStep`, `renderAll`

`TELA-RAPIDA`, `VIEWER-ZOOM`, `F33` e `F34` se repetem: inclua o texto após o nome.

Outros: `web.py`, pelo nome da rota e `*_ROUTE`; `export.py`, banners `# ----` (`plan`, `estimate`, `rendering`, `safe writing`, `one photo`, `the queue`, `CLI`); `static/css/NN-assunto.css`, também em partes, poucas marcas (`OVERVIEW-UI`, `DELIVER-UI`, `CROP-UI`, `F33`, `DETALHE`, `F37`); `index.html`, `PASSO 1|2|4`, `F09-`, `F34-`, `VISAO-GERAL-`, `AVISOS-`.

## Fluxo de dados

1. **Abrir:** tela → rotas de pasta ou seleção → `web.OpenJobManager` (uma abertura por vez) → `session.create_session`.
2. **Ler:** `opening.gather` (cada arquivo uma vez, `thumbnail_and_measure`) → manifesto → `groups.build`.
3. **Propor:** `_edit_all` → `_first_proposal` (`tone.propose`, `tone.fit`) → `_smooth_group` → alertas; com perfil, `_learned_edits` soma por cima e a base guardada é a pura.
4. **Persistir:** calcula tudo, depois uma transação.
5. **Editar:** rascunho em `preview.ProxyCache` sem gravar; ao soltar, `autosave_controls` → `_write_photo_revision`. Revisão velha da tela dá `RevisionConflict` (409).
6. **Gravar:** `web.ExportManager` ou `queue.QueueRunner` → `export.run_export_multi` → `load_full_linear` → `geometry` + `tone` → `encode_jpeg` → `_ensure_current` → `_write_safely`.
7. **Depois:** `server._learn` → `learner.Learner` → `learnstore.train`.

A tela só recebe `/static/app.js` e `/static/styles.css` (rota fixa em `do_GET`) além da página.

## Invariantes técnicas

| Regra | Símbolo |
|---|---|
| Banco e cache fora da origem; destino validado | `preview.validate_outside_source`, `export._validate_destination` |
| Migração tudo ou nada, com cópia; banco mais novo recusado | `session._migrate`, `_backup_database`, `DatabaseTooNew` |
| Banco novo nasce inteiro ou não nasce | `session._create_database` |
| Revisões imutáveis, salvo fusão de autosave não usado | `_insert_revision`, `_write_photo_revision`, `_revision_in_use` |
| Desfazer: 500 passos pequenos e 100 de massa | `UNDO_LIMIT`, `UNDO_MASS_LIMIT`, `_push_undo` |
| Versão do motor entra na chave de entrega | `export.ENGINE_VERSION`, `item_key` |
| Assinatura do QA: hash de `tone, features, autoadjust, presets, color, develop, geometry, detail` e versões de bibliotecas | `photoqa.engine.SOURCES`, `signature` |
| Motor do aprendizado identificado por comportamento | `learning.engine_id` |
| Uma exportação por ensaio (concessão com batimento) | `export_acquire_lease`, `export._Heartbeat` |
| Temporário exclusivo, validação, reserva com identidade, sem sobrescrever | `_write_safely`, `_is_our_reservation`, `_promote` |
| `os.link` só em saída privada | `inventory.write_exclusive` |
| Ler foto fora de `ReviewSession._lock` e reconferir | `_warm_thumbs`, `_adapt_plan`, `_unchanged_since` |
| Carga por sessão; rascunhos em fila própria | `_load_locks`, `DraftTurns` |
| Trava por arquivo; NEF nativo serializado | `ProxyCache._key_locks`, `_native_decoding` |
| Uma instância do programa; `fotolote.vivo` só se solta quando o processo termina | `launcher.acquire_lock`, `launcher.hold_instance` |

A ordem global entre travas não está documentada.

## Ordem segura para migração

**De esquema:** um único autor por lote. (1) Teste que abre um banco da versão anterior. (2) `_step_vN_to_vN+1` em `MIGRATIONS` e `SCHEMA_VERSION`. (3) Ajustar `_create_database`, as colunas soltas de `_open_db` (`iso`, `batch_id`, `batch_pos`) e, se tocar decisões, `_library_triggers` e `_watch_decisions`. (4) Testar falha no meio, cópia e recusa de banco mais novo. O L13 prevê 12 → 13 na F48.

**De código:** tela em partes feita na F75. Mover trechos só com as fichas fechadas. Em `session.py`, os testes substituem atributos do módulo (`create_session`, `SCHEMA_VERSION`, `MIGRATIONS`, `UNDO_LIMIT`, `_open_db`): mantenha-os lá ou ajuste os testes no mesmo commit.

## Faixas de propriedade

Um escritor por arquivo em cada onda. `docs/` e Git são do coordenador.

| Faixa | Arquivos e seus testes | Cuidado |
|---|---|---|
| Imagem e saída | `export`, `inventory`, `opening`, `preview`, `develop`, `features`, `color`, `tone`, `autoadjust`, `detail`, `geometry`, `stacks`, `presets`, `photoqa/` | Avisar antes de tocar `engine.SOURCES` |
| Dados | `session`, `learnstore`, `learning`, `learner`, `archive`, `queue`, `selection`, `groups`, `regroup` | Único dono de migração |
| Servidor | `web`, `launcher`, `update` | Escreve o contrato de rotas antes |
| Tela | `static/`, `review_ui.test.cjs` | Um dono só enquanto não houver divisão |
