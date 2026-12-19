# Análise técnica de metadados das fotos

Inspeção somente leitura de 47 arquivos em `~/Downloads/fotos` (19/12/2026). Este relatório registra nomes técnicos já presentes nos arquivos; nenhum valor EXIF/XMP que possa identificar pessoas, locais ou datas de captura é reproduzido.

## Resultado por par

“Orig.” designa `ELI_*.JPG` ou `ESP_*.JPG`; “pronta” designa `PRONTAS-*.jpg`. Dimensões em pixels, largura × altura. Todos os arquivos listados abriram e passaram `PIL.Image.verify()` sem erro. As originais JPG ESP são detectadas pelo Pillow como MPO e têm 6016×4016; as ELI como JPEG e 2464×1632. Originais listadas têm EXIF (13 campos visíveis pelo Pillow); JPG ESP e o NEF também têm XMP, sem propriedades `crs:` encontradas. ELI não expõe XMP ao Pillow.

| ID | Orig. / medida | Pronta / medida | Observação técnica |
|---|---|---|---|
| 3179 | ELI 2464×1632 | 4928×3264 | Correspondência por número; pronta tem XMP `crs:` e ICC. |
| 3181 | ELI 2464×1632 | 4928×3264 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 3195 | ELI 2464×1632 | 4928×3264 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 3196 | ELI 2464×1632 | 4928×3264 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 3197 | ELI 2464×1632 | 4928×3264 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 3313 | `ESP_3313.NEF`* | 4016×6016 | Correspondência provável pelo número; ver exceção RAW abaixo. Pronta tem XMP `crs:` e ICC. |
| 3318 | ESP 6016×4016 | 3746×5612 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 3429 | ESP 6016×4016 | 3138×4700 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 3430 | ESP 6016×4016 | 3331×4990 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 3441 | ESP 6016×4016 | 4016×6016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5396 | ESP 6016×4016 | 4016×6016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5397 | ESP 6016×4016 | 4016×6016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5457 | ESP 6016×4016 | 6016×4016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5458 | ESP 6016×4016 | 6016×4016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5473 | ESP 6016×4016 | 5368×3583 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5507 | ESP 6016×4016 | 2657×3980 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5508 | ESP 6016×4016 | 6016×4016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5509 | ESP 6016×4016 | 4016×6016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5592 | ESP 6016×4016 | 3967×5943 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5657 | ESP 6016×4016 | 6016×4016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5658 | ESP 6016×4016 | 6016×4016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5659 | ESP 6016×4016 | 4016×6016 | Correspondência; pronta tem XMP `crs:` e ICC. |
| 5660 | ESP 6016×4016 | 6016×4016 | Correspondência; pronta tem XMP `crs:` e ICC. |

## Exceções e compatibilidade

- **Arquivo sem par de origem:** `PRONTAS-5599.jpg` (4016×6016) existe sem `ESP_5599.JPG`/`ELI_5599.JPG` correspondente na pasta.
- **NEF 3313:** Pillow abriu `ESP_3313.NEF` como TIFF, reportou apenas 120×160 e validou a estrutura que reconhece. Isso não valida a imagem RAW completa nem sua compatibilidade de revelação; a leitura do sensor com rawpy está no [levantamento complementar](README.md). O XMP foi lido, mas não apresentou campos `crs:`. A saída pronta 3313 é JPEG 4016×6016.
- **MPO:** as 17 originais ESP com extensão JPG são identificadas como MPO pelo Pillow, não JPEG simples. São decodificáveis por Pillow; compatibilidade com software que aceite apenas JPEG de imagem única não foi verificada.
- **Prontas:** as 24 `PRONTAS-*.jpg` têm EXIF (8 campos expostos), XMP embutido com namespace/propriedades `crs:` (edições Adobe Camera Raw/Lightroom) e perfil ICC embutido de 560 bytes. Pillow as identifica como JPEG e decodifica todas. A presença do XMP não garante que outros visualizadores apliquem os ajustes `crs:`; a compatibilidade semântica desses ajustes não foi testada.
- **Perfis:** não foi encontrado ICC embutido nos arquivos de origem ao inspecionar `Image.info`; não significa que não usem um espaço de cor declarado por outros campos ou metadados do contêiner. Prontas têm ICC, identificado posteriormente como Adobe RGB (1998).
- **Dimensões:** as prontas 3318, 3429, 3430, 5473, 5507, e 5592 têm dimensões diferentes das originais ESP 6016×4016, compatíveis com recorte/redimensionamento e/ou rotação. Inspeção de metadados não permite concluir qual operação foi aplicada.

## Método

Python 3 e Pillow 11.3.0 locais, em modo somente leitura: enumeração de extensões e quantidade; leitura de formato, dimensões, modo, `getexif()` e chaves de `Image.info`; contagem do ICC e do pacote XMP; busca textual no XMP por propriedades `crs:`; e `Image.verify()` para cada imagem. Nenhum campo privado foi copiado para o relatório. Nesta inspeção com Pillow nenhum pacote foi instalado, nenhuma imagem foi editada e nenhum dado foi enviado. A contagem reportada de campos EXIF é a visão do Pillow, não uma auditoria de todos os blocos/tags proprietários do fabricante.
