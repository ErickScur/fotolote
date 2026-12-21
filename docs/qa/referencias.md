# Referências privadas · contrato F38

[F38](../features/F38.md) · [L07A](../agentic/lotes/L07A.md) · [Protocolo de QA](protocolo.md)

A recepção é uma ferramenta local para a pessoa responsável preparar referências explicitamente autorizadas. Implementar a ferramenta não autoriza receber fotografias reais. F39, F40 e F41 continuam sujeitos aos próprios escopos e às permissões dos ensaios.

## Preparar uma coleta futura

Antes de receber qualquer ensaio, obter permissão específica para receber, manter, inspecionar, gerar medidas e, se necessária, criar cópia de trabalho. Explicar quais cópias ficam sob gestão e que o projeto não consegue apagar cópias externas. A autorização de descarte das cópias geridas é separada. Sem permissão vigente, não abrir imagens nem produzir derivados.

Configurar um destino privado fora do repositório e das pastas de origem, acessível apenas à pessoa responsável. Não usar pasta sincronizada com serviço externo. A ferramenta não configura serviços de backup ou sincronização; a escolha do destino e as permissões do sistema continuam sendo responsabilidade local.

Definir a unidade antes de contar: 300 pares completos representam pelo menos 600 imagens; NEF e JPEG da mesma tomada podem aumentar o número de arquivos sem criar outro par. Separar por ensaio, originais e finais. Se houver nomes diferentes, fornecer uma tabela de correspondência revisada. Candidatos por nome são sugestões; somente o vínculo explícito confirmado integra o manifesto. Colisões, rajadas ambíguas e múltiplas finais exigem decisão humana.

O helper puro `candidates(keys)` recebe agrupamentos já preparados pela pessoa responsável e só propõe uma correspondência quando há exatamente um antes e um depois por chave. Não procura fotos, não confirma o mapa e não resolve colisões. O manifesto precisa continuar declarando `correspondencias_confirmadas: true` após a revisão em bloco.

XMP é opcional e não comprova a edição inteira nem a intenção autoral. Não solicitar catálogo nem alterar metadados na origem. Gênero e condições são campos separados. Para estudo futuro de grupos, combinar autorização própria para sequências contínuas e marcações de mudança de luz; esta ficha não executa F31 ou análise estética.

O esquema implementado não ingere campos opcionais de gênero, condições ou marcações de luz. Na futura coleta autorizada, registrá-los separadamente em tabela privada, com IDs neutros, sem alterar a origem; caso sejam guardados pelo sistema, precisam entrar como artefato gerido e com a finalidade autorizada. Não há formulário de coleta ou tela nova nesta entrega.

Reservar cada ensaio inteiro a desenvolvimento, calibração ou reserva cega antes de analisar estilo. Nenhuma tomada do mesmo ensaio pode atravessar partições. Um ensaio reservado não pode ser usado para ajustar regras; F40/F41 precisam respeitar a partição e conferir a finalidade antes de cada operação.

## Manifesto UTF-8, versão 1

O manifesto de entrada declara `version: 1`, `correspondencias_confirmadas: true`, `ensaios` e `arquivos`. Seus caminhos são relativos à pasta de entrada, usando `/`; caminhos absolutos, escapes e links são recusados. A cópia persistida substitui nomes de origem por identificadores geridos. Não transportar EXIF, GPS, nome pessoal ou número de equipamento para o manifesto ou relatórios.

Cada ensaio usa `ensaio_id` neutro, `particao` (`desenvolvimento`, `calibracao`, `reserva_cega`), `permissions` explícitas, `granted_at` em data ISO e `external_copy_limit_ack: true`. Concessões posteriores precisam coincidir com as registradas. A partição permanece fixa e revogação não é desfeita por reingestão.

Cada arquivo declara `ensaio_id`, `pair_id`, `role` (`antes` ou `depois`), `path`, `size` em bytes, `sha256`, `format` (`NEF` ou `JPEG`), `width`, `height`, `icc` (SHA-256 do perfil incorporado ou `null`) e, opcionalmente, `xmp` com caminho relativo. Um par admite antes em NEF e JPEG da mesma tomada e uma final JPEG; cada combinação de par, papel e formato é única. A contagem de pares usa o vínculo explícito entre os papéis, independentemente da quantidade de arquivos.

O XMP tem limite de 64 KiB e leitura sem declarações/entidades externas. Persistir somente situação (`ausente`, `inválido`, `fornecido`) e ajustes numéricos permitidos, sem copiar o XML bruto. XMP ausente ou inválido não inutiliza um par válido. Os ajustes são Exposure2012, Contrast2012, Temperature, Tint, Highlights2012, Shadows2012, Whites2012 e Blacks2012; a presença não prova equivalência visual.

## API e linha de comando

`photoqa.reference_intake.ReferenceStore(destination, repository)` usa um destino explicitamente informado. IDs têm formato neutro `[ep][0-9]{3,12}`; recomenda-se `e001` para ensaio e `p001` para par. As operações são `intake(manifest, source)`, `status()`, `require(ensaio, purpose, partition=None)`, `artifact(ensaio, purpose, content)` e `revoke(ensaio, revoked_at)`.

Finalidades: `receber`, `manter`, `inspecionar`, `medir`, `copiar_trabalho`, `descartar` e `calibrar`. Receber exige também manter e inspecionar antes da leitura. A finalidade `calibrar` é sempre recusada na reserva cega. `require` permite exigir a partição exata; as ferramentas consumidoras precisam conferir finalidade, partição e revogação antes de cada operação. A checagem não concede autorização para trabalhos posteriores nem controla cópias externas.

`artifact` recebe bytes, sem caminho arbitrário, com finalidade `medir` ou `copiar_trabalho`, para registrar conteúdo gerido por ensaio. Ferramentas futuras devem usá-lo para medidas, perfis, caches e índices; não basta gravar um arquivo externo e presumir que a revogação o encontrará. A F38 prepara esse contrato; a análise em lote retomável (`photoqa batch`, [F39](../features/F39.md)) persiste snapshots versionados por par sob o mesmo registro `ownership.sqlite3` (`PRAGMA user_version = 3`, serializado por `journal.lock`), garantindo que `revoke` também os descarte e bloqueie novas execuções.

```sh
uv run --frozen python -m photoqa references intake --destination DESTINO_PRIVADO --repository REPOSITORIO --source ORIGEM --manifest MANIFESTO
uv run --frozen python -m photoqa references status --destination DESTINO_PRIVADO --repository REPOSITORIO
uv run --frozen python -m photoqa references require --destination DESTINO_PRIVADO --repository REPOSITORIO --ensaio e001 --purpose medir --partition desenvolvimento
uv run --frozen python -m photoqa references revoke --destination DESTINO_PRIVADO --repository REPOSITORIO --ensaio e001 --date 2026-12-21
```

Os nomes em maiúsculas são argumentos locais a substituir, nunca dados para versionar. No macOS com RTK, prefixar os comandos com `rtk`. A CLI mantém o envelope JSON `ok`/`data` ou `error`, sucesso 0 e entrada recusada 2; mensagens não incluem caminhos ou rastros. Os comandos existentes `test`, `compare` e `benchmark` permanecem disponíveis.

## Operação e limites

Receber lotes incrementais sem editar as fontes. Um lote só pode ser confirmado após validação integral; erros e divergências ficam isolados para decisão humana. Repetição idêntica deve retomar pelo conteúdo, sem duplicar pares. Não corrigir conflitos automaticamente nem presumir vínculo por ordem, horário ou semelhança do nome.

O índice JSON tem esquema próprio validado antes de qualquer operação. O registro privado `ownership.sqlite3` guarda a gestão de objetos e temporários antes de escrever conteúdo, incluindo identidade do arquivo, ensaio e hash. A revogação consulta esse registro para alcançar também escritas interrompidas e cópias que não chegaram à confirmação. Um nome reservado não é autorização para sobrescrever ou apagar um arquivo preexistente. Estado ou registro desconhecido/adulterado deve ser recusado, sem tentativa de reparo destrutivo.

A concessão pendente também precisa estar registrada antes de copiar: sem ela, a primeira ingestão interrompida teria objetos conhecidos, mas nenhuma autorização recuperável para descartá-los. Essa concessão permite concluir a revogação; não libera `require` para usar um lote ainda não confirmado.

O manifesto/índice é versão 1; o registro de armazenamento tem versão própria. Não há migração dos formatos experimentais produzidos durante esta implementação sintética. Para o primeiro uso autorizado, configurar um destino novo; preservar qualquer diretório anterior para revisão, em vez de apagar ou reaproveitar seus arquivos.

Uma trava exclusiva serializa as operações. Se o processo terminar abruptamente, a trava pode permanecer: antes de removê-la manualmente, confirmar que nenhum processo ainda usa aquele destino. Não apagar objetos ou o registro para “destravar”. A retomada confere o conteúdo e só remove temporários cuja gestão e identidade estejam comprovadas. O destino e seus ancestrais têm a identidade conferida novamente em cada operação; uma troca bloqueia a execução.

Colisões em arquivos auxiliares do SQLite (`-journal`, `-wal`, `-shm`) são recusadas antes de abrir o banco. Depois de uma interrupção durante a própria transação do registro, um auxiliar legítimo também pode exigir recuperação manual. Preservar o arquivo e confirmar sua gestão antes de qualquer recuperação; a ferramenta não o apaga automaticamente nem desliga a durabilidade para continuar.

A revogação tem identificador neutro do ensaio e data, bloqueia novas operações e invalida a autorização. Seu recibo não contém imagens ou caminhos privados. O descarte alcança somente artefatos geridos e autorizados; nunca remove originais ou promete apagar dados fora do destino gerido. Ferramentas futuras precisam registrar todo derivado, cache e índice sob o mesmo contrato para que a revogação também os alcance.

O uso em Windows, as permissões efetivas do volume e a leitura de NEFs reais exigem validação própria. Testes sintéticos e a integração com Pillow não constituem aceite visual, medição de desempenho em 2 mil fotos ou autorização de uso como treino.
