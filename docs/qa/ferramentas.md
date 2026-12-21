# Ferramentas locais de QA

Harness técnico independente de F01/F02. Python >=3.11, Pillow (com LittleCMS),
pytest e pytest-cov para testes. Executar da raiz, após instalar o ambiente
definido pelo projeto. Não lê diretórios nem procura fotos automaticamente.
Use exclusivamente fixtures sintéticas ou arquivos autorizados.

A recepção privada de pares usa `photoqa references`; consulte o [contrato F38](referencias.md) para manifesto, permissões, destino, retomada e revogação. Ela não autoriza coleta real nem substitui a futura análise em lote F39.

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
