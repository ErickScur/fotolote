---
name: foto-qa
description: Conferir, comparar ou medir imagens já renderizadas com o photoqa local, sem abrir nem enviar fotos.
argument-hint: test|compare|benchmark ARQUIVO [ARQUIVO]
---

# QA de imagem renderizada

Só para arquivo derivado que a pessoa autorizou. Critérios em `docs/qa/protocolo.md`, saídas em `docs/qa/ferramentas.md`.

```sh
uv run --frozen python -m photoqa test ARQUIVO        # o arquivo é legível e válido?
uv run --frozen python -m photoqa compare A B         # quanto dois arquivos diferem
uv run --frozen python -m photoqa benchmark ARQUIVO   # tempo de decodificar
```

- `test` não prova cor, qualidade nem aptidão para entrega.
- `compare` pede mesma dimensão, corte e perfil; diga quando não for o caso. Número não é gosto.
- `benchmark` não mede revelação, gravação nem lote. Não extrapole para 2 mil fotos.

Relate comando, código de saída, medidas e limites, com nome neutro no lugar do arquivo. Sem caminho, EXIF ou imagem na conversa. Para muitos pares, use `skills/photoqa/SKILL.md`.
