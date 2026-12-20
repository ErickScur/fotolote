# Edição inicial em lote

Projeto local para preparar ensaios de aproximadamente 2 mil fotos no Windows e macOS. A fotógrafa escolhe uma pasta, confere algumas imagens representativas, aprova a base de cada cena e revisa as exceções. Pode voltar a qualquer original. Sem plugin ou serviço remoto.

**F01 a F04 aceitas. Em validação, aguardando teste com fotos reais: [revisão F05](docs/features/F05.md), [exportação F06](docs/features/F06.md), [endireitar e cortar F07](docs/features/F07.md), [lançador F08](docs/features/F08.md), [modelos prontos F10](docs/features/F10.md), [parecidas F11](docs/features/F11.md), [fila F12](docs/features/F12.md), [vários destinos F13](docs/features/F13.md), [edição automática F22](docs/features/F22.md), [bancada F23](docs/features/F23.md), [avisos F24](docs/features/F24.md), [visão geral F25](docs/features/F25.md), [simplificação F26](docs/features/F26.md), [pasta movida e decisões F20](docs/features/F20.md) e [ajuste pela referência F21](docs/features/F21.md).** O [inventário](docs/features/F01.md), os [grupos de luz](docs/features/F03.md) e a [receita de tom e cor](docs/features/F04.md) funcionam por linha de comando. A receita adaptativa ainda não superou um ganho fixo na amostra. Consulte o [levantamento dos 47 arquivos](docs/analise/README.md) ou a [fila de entregas](docs/INDEX.md).

- [Roadmap ampliado e exemplos de presets](docs/roadmap.md)
- [Pesquisa da Paleta do Bruxo](docs/pesquisa/paleta-do-bruxo.md)
- [Oito outras ferramentas e experimento com 22 fotos](docs/pesquisa/comparativo.md)
- [Experiência da fotógrafa](docs/VISION.md)
- [Arquitetura e pesquisa de tecnologias](docs/arquitetura.md)
- [Decisões e dúvidas](docs/DECISIONS.md)
- [Validação em ensaios reais](docs/qa/protocolo.md)
- [Instruções para agentes](AGENTS.md)

## Abrir a revisão local

Depois de `uv sync --frozen` feito uma vez, dê dois cliques em **Abrir Fotolote.command** (macOS) ou **Abrir Fotolote.bat** (Windows, ainda não testado). O instalador para Windows e a atualização automática estão descritos em [instalar no Windows](docs/instalar-no-windows.md) e na [F27](docs/features/F27.md). O programa guarda banco e prévias na pasta de dados da usuária, fora das fotos. Para criar o ícone na Área de Trabalho do Windows, execute `scripts/criar-atalho-windows.ps1`. Use **Escolher pasta…** para apontar as fotos e **Fechar o programa** para encerrar. O modo abaixo, pelo terminal, continua disponível.

Na raiz do projeto, com uv instalado, execute

```sh
uv sync --frozen
uv run --frozen python -m fotolote.web --db local/F05/sessoes.sqlite --cache local/F05/previas
```

O navegador abre automaticamente. Mantenha o terminal aberto e guarde o endereço de acesso em privado. Use uma pasta exclusiva para prévias e mantenha o banco e as prévias fora da pasta das fotos.

1. Em **1. Fotos**, escolha a pasta e clique em **Abrir pasta de fotos**. O programa edita todas as fotos sozinho.
2. Em **2. Editar as fotos**, a visão geral mostra todas já editadas. Dois cliques abrem uma foto na bancada: **Luz e Cor**, **Modelos prontos** (um clique aplica, **Nenhum** tira) e **Cortar e girar** (tecla R). O que você ajusta fica guardado sozinho. Selecione várias para copiar os ajustes da foto atual. Use **X** para deixar uma foto fora da gravação. Fotos com aviso trazem a explicação e, quando há, a correção em um clique. **Fotos parecidas** junta as rajadas. Ctrl+Z desfaz.
3. Em **3. Gravar**, escolha a pasta (pen drive ou pasta nova, nunca a pasta das originais) e o tipo, e clique em **Gravar as N fotos**. São gravadas todas as fotos que o programa conseguiu ler e que você não deixou de fora. Dá para gravar em até quatro pastas de uma vez e deixar o ensaio na fila para gravar depois.

Se a pasta das fotos mudar de lugar (por exemplo do SSD para o HD), o programa avisa e pede a pasta nova; os ajustes continuam guardados. Em **Cuidar deste ensaio e do computador**, no Passo 1, é possível liberar o espaço das prévias e guardar ou trazer as decisões de um ensaio.

Para exportar sem navegador, use a linha de comando com o mesmo banco.

```sh
uv run --frozen python -m fotolote.export --db local/F05/sessoes.sqlite --dest PASTA_DE_DESTINO --profile pen_drive
```

Opções: `--profile banlek`, `--adobe-rgb` (somente quando o laboratório pedir), `--copyright` e `--creator`. A saída é um resumo em JSON. Ao abrir um banco criado antes da F06, o programa guarda uma cópia de segurança ao lado dele antes de atualizar.

Encerre com Ctrl+C no terminal. O banco guarda as decisões. A instalação padrão funciona sem detecção facial. Para ativar o aviso **Rosto escuro**, o ambiente precisa de OpenCV com `FaceDetectorYN` e da variável `FOTOLOTE_YUNET_MODEL` apontando para um modelo YuNet local.

## Avaliar o primeiro lote

Nesta máquina, abra `local/L01/galeria/index.html` para comparar cinco revelações do NEF 3313 e dois controles JPEG com as referências. O [relatório F02](docs/features/F02.md) explica as receitas, os tempos, os limites e a reprodução. O [inventário F01](docs/features/F01.md) explica os pares e conflitos. A pasta privada fica fora do Git. O piloto completo ainda depende da validação da revisão e da exportação pela fotógrafa.

Para o lote F03–F04, abra `local/L02/tom-r3/index.html` e compare neutra, ganho fixo, adaptativa e final de cada foto. Os grupos propostos estão em `local/L02/grupos-r2.json`.

## Desenvolvimento

Execute na raiz com Python e uv. Para inventariar, substitua PASTA e escolha um nome de saída novo.

```sh
uv sync --frozen
uv run --frozen python -m harness preflight
uv run --frozen python -m harness brief
uv run --frozen python -m harness verify
uv run --frozen python -m fotolote PASTA local/ensaio.json --session ensaio-01
```

Para testar a interação da revisão sem navegador, execute também `node --test tests/review_ui.test.cjs` com Node.js. O aplicativo em si dispensa Node.js.

Consulte [comandos, skills e retomada](docs/agentic/sessao.md), [escopo L01](docs/agentic/lotes/L01.md), [plano L03 (MVP Windows 11)](docs/agentic/lotes/L03.md), [lote autônomo L04](docs/agentic/lotes/L04.md) e [QA das prévias](docs/qa/ferramentas.md). Os testes automáticos usam dados sintéticos. A aprovação das imagens depende da fotógrafa.
