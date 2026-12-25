# Ferramentas locais de QA

Harness técnico independente de F01/F02. Python >=3.11, Pillow (com LittleCMS),
pytest e pytest-cov para testes. Executar da raiz, após instalar o ambiente
definido pelo projeto. Não lê diretórios nem procura fotos automaticamente.
Use exclusivamente fixtures sintéticas ou arquivos autorizados.

A recepção privada de pares usa `photoqa references` ([contrato F38](referencias.md)) e a comparação retomável em lote sobre referências autorizadas usa `photoqa batch` ([F39](../features/F39.md)). O mapa de estilo usa `photoqa style` ([F40](../features/F40.md)). Implementar as ferramentas não autoriza coleta real nem substitui avaliação visual humana.

```sh
uv run --frozen python -m photoqa test ARQUIVO
uv run --frozen python -m photoqa compare A B --max-mae 3 --max-rmse 5 --max-error 30
uv run --frozen python -m photoqa benchmark ARQUIVO --repetitions 5
uv run --frozen python -m pytest tests/test_photoqa.py --cov=photoqa --cov-branch --cov-fail-under=80
```

O módulo também funciona como `python -m photoqa` no ambiente instalado.
Todos os comandos aceitam `--max-pixels N`, inteiro entre 1 e 25000000
(padrão 25000000). Repetições: 1–100, padrão 5. Opções vêm após o subcomando.
Nomes iniciados por hífen podem ser precedidos de `--`.

Cada invocação produz um objeto JSON em stdout, sem caminhos, nomes de perfil,
EXIF, identificadores de câmera ou traceback. Erros de argumentos também são JSON;
consulte esta página para sintaxe (não há saída textual de `--help`).
Saída 0: verificação concluída; 1: comparação fora dos limites; 2: entrada inválida,
decodificação/perfil incompatível ou limite de recursos. Envelope `ok`, com `data`
ou `error`. Uma comparação fora do limite mantém as métricas em `data`.

## Contrato das imagens

JPEG, PNG ou TIFF, quadro único, RGB de 8 bits exposto pelo Pillow, sem alpha ou
transparência, ICC incorporado obrigatório e utilizável pelo LittleCMS. Sem
presunção de sRGB quando ICC está ausente. Orientação EXIF ausente equivale a 1;
outros valores são recusados: a saída renderizada deve já estar orientada.
`test` força decodificação completa e valida transformação ICC para sRGB.
Não atesta fidelidade do perfil à captura nem qualidade estética.

`compare` recusa dimensões diferentes. Converte ambas em memória para sRGB,
intenção colorimétrica relativa, sem compensação adicional de ponto preto.
Métricas sobre valores RGB codificados de 8 bits, canais com peso igual:
MAE (erro absoluto médio), RMSE, máximo absoluto e PSNR (pico 255).
Imagens idênticas retornam PSNR `null` (infinito matemático) e `identical: true`.
Limites opcionais MAE/RMSE/erro máximo: números finitos entre 0 e 255,
inclusivos; todos devem passar. Sem limites, a conclusão apenas confirma que
a comparação foi executada. Não existe limiar universal de aceitação fotográfica.
Não calcula Delta E, SSIM, registro geométrico, máscaras ou diferenças perceptuais;
mesma geometria não garante conteúdo alinhado. Não redimensiona nem corta.

## Benchmark e segurança operacional

Valida a imagem uma vez e depois cronometra abertura, validação de perfil/orientação
e decodificação, sem transformação ICC nos intervalos. Retorna amostras em segundos,
mediana e p95 por posto mais próximo. Cache do sistema já pode estar aquecido.
`rgb_payload_bytes` = largura × altura × 3 é somente carga RGB teórica;
`peak_ram_bytes: null` indica que RAM de pico **não foi medida**.
Pillow, codecs, armazenamento interno por pixel, perfis e cópias usam memória extra;
comparação mantém duas fontes, duas conversões e uma diferença simultaneamente.
Limite de pixels não é quota de RAM nem limite de tamanho de arquivo ou tempo.
Não há isolamento de codecs, timeout ou garantia contra arquivo hostil; use
limites de processo do sistema se necessário. TIFF de profundidade superior pode
ser exposto pelo Pillow como RGB de 8 bits: isto não certifica profundidade original.

Não modifica nem salva imagens, não envia dados e não registra metadados sensíveis.
Falhas são sanitizadas para evitar exposição de caminhos. Não mede motor RAW,
throughput de lote, memória de pico, desempenho em 2000 fotos ou compatibilidade
Windows. Validação visual continua a cargo da fotógrafa. Testes usam apenas
imagens geradas em diretórios temporários, incluindo integração Pillow/LittleCMS
real e E2E por subprocessos.

## Análise em lote retomável (`photoqa batch` · F39)

Opera sobre o repositório privado já ingerido e autorizado pela F38 (finalidades
`inspecionar` e `medir`), mantendo `test`, `compare`, `benchmark` e `references`
intactos. Identificador neutro de lote no formato `[bl][0-9]{3,12}` (ex.: `b001`).

```sh
uv run --frozen python -m photoqa batch plan b001 --ensaio e001 --workers 2 --register-local
uv run --frozen python -m photoqa batch run b001
uv run --frozen python -m photoqa batch resume b001
uv run --frozen python -m photoqa batch report b001
```

- **Resolução do destino privado**: `--destination` explícito, variável local
  `PHOTOQA_DESTINATION` ou registro local neutro em `local/photoqa/batches.json`
  (ignorado pelo Git, criado sob demanda com `--register-local` no `plan`, com
  trava própria, permissões privadas e recusa de colisão). Em sandboxes que
  bloqueiam o cache do `uv`, usar `.venv/bin/python -m photoqa batch ...`.
- **Subparsers dedicados**: `plan` aceita `--ensaio`, `--before-source auto|jpeg|nef`,
  `--max-pixels`, `--max-mae`, `--max-rmse`, `--max-error`, `--workers`,
  `--memory-budget-mb` e `--register-local`; `run`/`resume` aceitam `--workers`,
  `--memory-budget-mb` e `--max-pairs`; `report` é somente leitura. Flags de uma
  operação são recusadas nas demais (saída `2`).
- **Adaptador separado de `core.py`**: NEF é revelado em memória com perfil neutro
  versionado em `rawpy` (nunca passado diretamente ao comparador RGB8); JPEG aplica
  orientação EXIF em memória e usa perfil ICC incorporado ou EXIF `ColorSpace = 1`
  declarado. Perfil indeterminado, formato não suportado, dimensão acima do limite,
  geometria incompatível ou fonte ausente ficam `pending`; falhas de decodificação
  ou integridade ficam isoladas no par afetado como `error`.
- **Persistência, retomada e revogação**: fila limitada em `ThreadPoolExecutor`,
  trava exclusiva por lote (`batch-<id>.lock`) e escritor único persistindo JSON
  versionado por par sob `ownership.sqlite3` (`batch:<id>:<seq>`), coberto por
  `photoqa references revoke`. Reexecução sem mudanças valida integridade e
  decodifica zero pares; mudanças isoladas invalidam apenas os pares afetados.
- **Códigos de saída e interpretação**: `0` concluído/planejado sem erros nem
  limites excedidos; `1` comparação `out_of_limits` (métricas mantidas em `data`)
  ou execução interrompida (`SIGINT`/`SIGTERM`); `2` entrada inválida, permissão,
  partição, revogação, trava, estado adulterado ou par em `error`. Métricas são
  técnicas em sRGB 8 bits e não representam estilo, preferência ou aceite visual.

## Mapa de estilo (`photoqa style` · F40)

Lê ensaios da F38 em `desenvolvimento` ou `calibracao`, com `inspecionar` e `medir`.
A reserva cega é recusada antes de abrir qualquer arquivo.

```sh
uv run --frozen python -m photoqa style measure --ensaio e001
uv run --frozen python -m photoqa style report --labels ARQUIVO
```

- `measure` aceita `--before-source auto|jpeg|nef`, `--max-pixels` e `--max-pairs`.
  Grava par a par e retoma sem decodificar o que não mudou. Mudança no motor do
  Fotolote ou no método refaz a medida.
- `report` aceita `--ensaio` repetido; sem ele, usa todos os permitidos já medidos.
  Nada do relatório é gravado. `--labels` é um arquivo seu, fora do repositório
  ([como escrever](separar-pares.md#5-escrever-os-rótulos)).
- Os dois aceitam `--destination` e `--repository`, como `batch`.
- Saídas: `0` completo; `1` interrompido ou parcial; `2` recusa ou erro em algum par.
- Toda conclusão traz denominador, método, incerteza e exclusões por motivo. Só
  números e IDs neutros saem. As medidas não dizem qualidade nem preferência.
- `automatico_atual` compara a edição automática de uma foto sozinha, sem a
  suavização entre vizinhas do grupo e sem detector de rosto.

## Prova cega (`photoqa trial` · F41)

Compara o automático atual (A), uma receita única (B) e receitas por contexto (C) em
ensaios da `reserva_cega`. Formato da configuração e regras em
[L10](../agentic/lotes/L10.md#f41--contrato). A ferramenta não ativa nem treina nada.

```sh
uv run --frozen python -m photoqa trial freeze t001 --config ARQUIVO --labels ARQUIVO
uv run --frozen python -m photoqa trial open t001
uv run --frozen python -m photoqa trial next t001
uv run --frozen python -m photoqa trial rate t001 --item i001 --version V1 --luz aceito --cor ajuste_leve --detalhe aceito --ativos 35
uv run --frozen python -m photoqa trial close t001
uv run --frozen python -m photoqa trial report t001
```

- `next` devolve os nomes dos arquivos JPG a abrir na pasta privada. Avalie todas as
  versões listadas; quando alternativas coincidem, há menos de três.
- Notas: `aceito`, `ajuste_leve` ou `refazer`. `--ativos` é o tempo de correção em
  segundos, `--espera` é opcional e `--grave MOTIVO` pode repetir. `--corrigir` muda uma
  nota e fica contado.
- Parou no meio? Repita o mesmo comando. Se o processo foi morto, sobra um arquivo
  `trial-t001.lock` ou `trial-abertura.lock` na pasta privada: confira que nada está
  rodando antes de apagá-lo.
- “Arquivo auxiliar inesperado” quer dizer que o processo morreu dentro de uma gravação
  do registro (contrato da [F38](referencias.md)). Não apague o `-journal`: sem ele o
  registro pode se perder. Confira que nada está rodando, copie a pasta privada e deixe
  o SQLite concluir, com o caminho do seu `ownership.sqlite3`. Deve responder `ok`:

```sh
uv run --frozen python -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(c.execute('PRAGMA integrity_check').fetchone()[0]); v=c.execute('PRAGMA user_version').fetchone()[0]; c.execute(f'PRAGMA user_version={v}'); c.close()" CAMINHO/ownership.sqlite3
```

- Até `close`, nenhuma saída diz qual versão é qual. As finais só são lidas ali.
- Motor ou ferramenta diferente do congelado recusa a prova. Congele só depois de
  integrar tudo o que muda a imagem.
- Saídas: `0` completo; `1` interrompido ou incompleto; `2` recusa.

## ladder: onde o automático erra (F53)

`uv run --frozen python -m photoqa ladder --destination D --repository R [--ensaio eNNN ...]`

Só leitura, JSON na saída, sem estado. Sem `--ensaio`, mede todos os permitidos; reservado, revogado ou sem permissão de inspecionar e medir é recusado.

- `degraus` E1 a E6: delta E 76 até a final, em mediana e em média com teto de 40, resumidos por ensaio pelas duas formas. `geral` dá o mesmo peso a cada ensaio.
- E2 a E6 olham a final da própria foto: são **teto**, não ganho prometido. `atalho` usa a correção mediana de 3 fotos sorteadas, medida nas outras.
- `diferencas`: P = E1 − E2 e C = E2 − E4, na mediana; R = E5 − E6, na média com teto. As regras de decisão estão na [F53](../features/F53.md).
- `remendo`: pares em que blocos somando 3% da área útil sobram, depois de E5, 3,0 ou mais acima do bloco típico do próprio par. Pega o retoque pequeno, que R não vê.
- `subiu_em_512`: pares em que um degrau piorou na medida final.
- `gravado`: ajustes no XMP das finais. `sem_dado` (nenhum ajuste), `nao_lido` (XMP ilegível ou só estendido) e `campos_nao_lidos` nunca são zero.

**Piso dela, sem travar.** Sortear 5 ensaios e 4 fotos entregues em cada um. Ela reedita do original sem olhar a entregue, com o mesmo programa e a mesma exportação, numa pasta nova. A distância entre as duas finais é o menor erro realista; o comando ainda não faz essa conta.
