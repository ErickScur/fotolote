---
name: photoqa
description: Medir pares antes/depois autorizados em lote (photoqa batch, style, trial), com retomada, sem abrir fotos ou manifestos.
---

# PhotoQA retomável em lote

Use para planejar, executar, retomar e relatar comparações técnicas locais sobre pares autorizados no repositório privado da F38 (`photoqa batch`). Funciona de modo equivalente no Claude Code, no Codex e no Antigravity. Consulte `docs/qa/ferramentas.md`, `docs/qa/referencias.md` e `docs/qa/protocolo.md`.

## Pré-requisitos

- Ambiente sincronizado na raiz do projeto com Python >=3.11 e `uv run --frozen python -m photoqa` (ou `.venv/bin/python -m photoqa` quando o sandbox bloquear o cache do `uv`).
- Destino privado da F38 já ingerido e autorizado com finalidades `inspecionar` e `medir`, fora do repositório Git.
- Resolução local do destino privado sem expor caminhos na conversa: `--register-local` no `plan` (registra o vínculo neutro `LOTE -> destino` em `local/photoqa/batches.json`, ignorado pelo Git) ou variável de ambiente `PHOTOQA_DESTINATION`. O identificador do lote é neutro (`b001`, formato `[bl][0-9]{3,12}`).

## Comandos retomáveis

```sh
uv run --frozen python -m photoqa batch plan b001 --ensaio e001 --workers 2
uv run --frozen python -m photoqa batch run b001
uv run --frozen python -m photoqa batch resume b001
uv run --frozen python -m photoqa batch report b001
```

Sobre as mesmas referências, `photoqa style` mede o mapa de estilo (F40) e `photoqa trial` conduz a prova cega (F41). Sintaxe em `docs/qa/ferramentas.md`. Mudar o código do motor invalida prova aberta (I10).

Opções explícitas quando necessárias: `--partition`, `--before-source auto|jpeg|nef`, `--max-pixels N`, `--max-mae X`, `--max-rmse X`, `--max-error X`, `--workers N`, `--memory-budget-mb N`, `--max-pairs N`.

## Uso de manifesto, estado e passagem entre ferramentas

1. Nunca abrir o manifesto da F38, `state.json`, `ownership.sqlite3`, imagens ou caminhos privados na conversa.
2. O processo local `photoqa batch` resolve o identificador neutro do lote e valida sozinho permissões, partição, revogação, hashes e estado versionado.
3. Cada par concluído é persistido de forma atômica por um único escritor sob o registro de gestão da F38, coberto por `photoqa references revoke`.
4. Ao interromper e retomar (inclusive trocando entre Claude Code, Codex e Antigravity, uma ferramenta por vez na mesma árvore), `resume` valida integridade e pula pares concluídos inalterados (`decoded_pairs: 0` quando nada mudou).
5. Mudanças isoladas de entrada ou opções invalidam apenas os pares afetados ao replanejar com `plan`.

## Interpretação das métricas

- As métricas (`mae`, `rmse`, `max_error`, `psnr_db`) são medidas técnicas em sRGB 8 bits após adaptação em memória (NEF via revelação neutra versionada em `rawpy`; JPEG com orientação EXIF e perfil ICC ou sRGB declarado via EXIF `ColorSpace = 1`).
- Nunca rotular métricas como estilo, preferência, qualidade fotográfica ou aceite visual.
- A saída distingue explicitamente:
  - `ok`: comparado dentro dos limites explícitos (ou sem limites configurados).
  - `out_of_limits`: comparado fora de pelo menos um limite explícito (saída 1, métricas preservadas em `data`).
  - `pending`: não comparável por condição declarada (`perfil_indeterminado`, `formato_nao_suportado`, `dimensao_acima_do_limite`, `geometria_incompativel`, `fonte_antes_ausente`).
  - `error`: erro de execução/integridade isolado naquele par (saída 2, sem ocultar os demais pares).
  - `not_processed`: par ainda não processado.

## Proteção de dados e limites

- Nunca copiar, editar ou enviar imagens, derivados, manifestos, EXIF, perfis ICC brutos ou caminhos absolutos para chat, logs, issues ou serviços externos.
- Operação estritamente local e sem rede. Não inferir desempenho real de 2 mil fotos nem compatibilidade Windows a partir de medições sintéticas.
- Os comandos de `skills/foto-qa/SKILL.md` e `references` permanecem independentes.

## Formato de relatório

Relatar apenas com identificadores neutros: `batch_id`, `ensaio_id`, `particao`, `run_id`, versão da ferramenta e do adaptador, contagens por estado (`total`, `ok`, `out_of_limits`, `pending`, `error`, `not_processed`), estatísticas agregadas (quando existirem), telemetria da execução (`decoded_pairs`, `cache_hits`, `workers_used`, duração, `p95_seconds`, `peak_ram_bytes`, `state_bytes`), código de saída e pendências/limites explícitos.
