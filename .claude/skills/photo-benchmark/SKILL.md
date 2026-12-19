---
name: photo-benchmark
description: Medir o tempo de decodificação de uma imagem renderizada usando photoqa, sem atribuir ao resultado custo de revelação ou lote.
---

# Benchmark de decodificação

Use para medir somente a decodificação de um arquivo já renderizado. Consulte `docs/qa/protocolo.md` e `docs/qa/ferramentas.md` para método, campos e limitações registrados pela CLI.

## Operação

1. Identifique formato e tamanho do arquivo, sem registrar EXIF ou dados pessoais.
2. Execute na raiz do projeto:

   ```sh
   uv run --frozen python -m photoqa benchmark ARQUIVO
   ```

3. Registre máquina, sistema, versão da ferramenta, formato/resolução quando disponíveis, condições de cache e tempo reportado. Repita somente se o procedimento documentado pedir; não invente agregações.

## Exemplo

```sh
uv run --frozen python -m photoqa benchmark ./saida/previa.jpg
```

## Limites e segurança

- O benchmark mede decodificação da imagem renderizada. Não mede revelação RAW, comparação, exportação, revisão humana, throughput de lote ou desempenho em 2 mil fotos.
- Não extrapole o tempo de um arquivo para prometer duração de lote ou desempenho em outra máquina.
- Use somente arquivo autorizado e local. Não alterar, copiar para fora do ambiente privado ou enviar imagem a serviço externo.
- Para capacidade de lote, siga o protocolo de escala em `docs/qa/protocolo.md`, com conjunto autorizado e condições explicitadas.

## Saída

Informe comando, resultado/exit code, tempo e condições efetivamente observadas. Identifique o escopo como decodificação de uma imagem; liste fatores ausentes que impedem extrapolação.
