---
name: photo-compare
description: Comparar duas imagens já renderizadas localmente com photoqa sem modificar nem publicar as imagens.
---

# Comparação de imagens renderizadas

Use para uma comparação técnica delimitada entre duas imagens já renderizadas. Consulte `docs/qa/protocolo.md` e `docs/qa/ferramentas.md` para interpretação e formatos admitidos.

## Operação

1. Confirme que A e B são arquivos renderizados autorizados, da mesma finalidade de comparação. Não trate comparação técnica como decisão estética.
2. Na raiz do projeto, rode:

   ```sh
   uv run --frozen python -m photoqa compare A B
   ```

3. Registre medidas e avisos que a ferramenta realmente apresentar. Para comparação visual humana, mantenha monitor, perfil, escala e zoom equivalentes; só avalie dimensões correspondentes e informe diferenças de preparação.

## Exemplo

```sh
uv run --frozen python -m photoqa compare ./ensaio/base.jpg ./ensaio/proposta.jpg
```

## Limites e segurança

- A saída numérica não substitui inspeção visual nem valida intenção de corte, pele ou estilo. Uma métrica global não autoriza liberar grupos ou lotes.
- O comando é somente para imagens renderizadas e não revela RAW. Não modifique os arquivos nem envie-os a terceiros.
- Evite divulgar nomes, caminhos absolutos, EXIF, rostos ou amostras. Use identificadores locais neutros em evidências.
- Não comparar imagens de dimensões, recortes ou perfis incompatíveis sem declarar a limitação; não inferir superioridade a partir de uma medida isolada.

## Saída

Relate os dois identificadores neutros, comando, métricas/avisos apresentados e condições relevantes (dimensões, perfil ou alinhamento, se conhecidos). Declare explicitamente que a comparação não é aceite visual nem validação de lote.
