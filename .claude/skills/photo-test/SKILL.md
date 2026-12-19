---
name: photo-test
description: Validar a leitura de uma imagem já renderizada pela CLI local do photoqa, sem alterar o arquivo.
---

# Teste de imagem renderizada

Use este fluxo para verificar um arquivo individual já renderizado, não para revelar RAW nem avaliar qualidade artística. Consulte `docs/qa/protocolo.md` e, quando disponível, `docs/qa/ferramentas.md` para os critérios e detalhes atuais da ferramenta.

## Operação

1. Confirme que o caminho identifica uma imagem derivada/renderizada autorizada e que a tarefa é somente leitura. Não abra, copie, mova ou envie fotos para serviços externos.
2. Execute na raiz do projeto:

   ```sh
   uv run --frozen python -m photoqa test ARQUIVO
   ```

3. Preserve a saída do processo de forma resumida. Não inclua caminho absoluto, EXIF completo ou imagem em logs/relatórios compartilhados. Se houver erro, reporte apenas o necessário para localizar a falha sem revelar metadados privados.

## Exemplo

```sh
uv run --frozen python -m photoqa test ./saida/previa.jpg
```

## Limites e segurança

- O comando verifica a imagem renderizada conforme os validadores implementados; não prova fidelidade de cor, qualidade estética, integridade do original ou aptidão para entrega.
- Nunca use original como destino de escrita. Não execute comandos de reparo que sobrescrevam a imagem.
- Use cópias sintéticas em testes automatizados. Fotos e derivados permanecem privados e fora do Git.
- Se a CLI não estiver instalada ou a saída não explicar o resultado, registre o bloqueio em vez de inferir aprovação.

## Saída

Informe arquivo identificado por nome não sensível ou código local, comando executado, resultado/exit code, falhas reportadas e limites da verificação. Não declare aceite visual.
