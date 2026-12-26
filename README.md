# Edição inicial em lote

Projeto local para preparar ensaios de aproximadamente 2 mil fotos no Windows e macOS. A fotógrafa escolhe uma pasta ou algumas fotos, o programa edita tudo sozinho, ela ajusta o que quiser e grava as entregas. Pode voltar a qualquer original. Sem plugin ou serviço remoto.

O estado de cada entrega, com o que está aceito e o que ainda aguarda teste com fotos reais, está no [índice](docs/INDEX.md). O que está aberto, em [pendências](docs/pendencias.md). Há também o [levantamento dos 47 arquivos](docs/analise/README.md).

- [Roadmap ampliado e exemplos de presets](docs/roadmap.md)
- [Pesquisa da Paleta do Bruxo](docs/pesquisa/paleta-do-bruxo.md)
- [Oito outras ferramentas e experimento com 22 fotos](docs/pesquisa/comparativo.md)
- [Experiência da fotógrafa](docs/VISION.md)
- [Arquitetura e pesquisa de tecnologias](docs/arquitetura.md)
- [Decisões e dúvidas](docs/DECISIONS.md)
- [Validação em ensaios reais](docs/qa/protocolo.md)
- [Instruções para agentes](AGENTS.md)

## Abrir a revisão local

Depois de `uv sync --frozen` feito uma vez, dê dois cliques em **Abrir Fotolote.command** (macOS) ou **Abrir Fotolote.bat** (Windows, ainda não testado). O instalador para Windows e a atualização automática estão descritos em [instalar no Windows](docs/instalar-no-windows.md) e na [F27](docs/features/F27.md). O programa guarda banco e prévias na pasta de dados da usuária, fora das fotos. Para criar o ícone na Área de Trabalho do Windows, execute `scripts/criar-atalho-windows.ps1`. Use **Escolher uma pasta…** para apontar as fotos e **Fechar o programa** para encerrar. O modo abaixo, pelo terminal, continua disponível.

Na raiz do projeto, com uv instalado, execute

```sh
uv sync --frozen
uv run --frozen python -m fotolote.web --db local/F05/sessoes.sqlite --cache local/F05/previas
```

O navegador abre automaticamente. Mantenha o terminal aberto e guarde o endereço de acesso em privado. Use uma pasta exclusiva para prévias e mantenha o banco e as prévias fora da pasta das fotos.

1. Em **1. Fotos**, use **Escolher uma pasta…** e **Abrir pasta de fotos**, ou **Escolher fotos**. O programa edita todas sozinho. Os ensaios já abertos ficam na lista para continuar.
2. Em **2. Editar as fotos**, a visão geral mostra as fotos já editadas. Dois cliques abrem a bancada, com **Modelos prontos** (um clique aplica, **Nenhum** tira), **Luz**, **Cor**, **Detalhe** e **Corte** (tecla R). O que você ajusta é salvo sozinho. **Aplicar a este grupo** e **Aplicar a todas** levam os ajustes às demais. **X** deixa uma foto fora da gravação. **Fotos parecidas** junta as rajadas. **Falhas de leitura** aparece quando um arquivo não pode ser lido. Ctrl+Z desfaz.
3. Em **3. Gravar**, escolha a pasta (pen drive ou pasta nova, nunca a pasta das originais) e o tipo, e grave. Vão todas as fotos legíveis que você não deixou de fora. Dá para gravar em até quatro pastas de uma vez e deixar o ensaio na fila.

Se a pasta das fotos mudar de lugar, use **Localizar pasta** no menu **Ensaio**; os ajustes continuam guardados. O mesmo menu cria uma cópia dos ajustes, **Restaurar ajustes** fica na lista de ensaios e o espaço das prévias é liberado em **Configurações**.

Para exportar sem navegador, use a linha de comando com o mesmo banco.

```sh
uv run --frozen python -m fotolote.export --db local/F05/sessoes.sqlite --dest PASTA_DE_DESTINO --profile pen_drive
```

Opções: `--profile banlek`, `--adobe-rgb` (somente quando o laboratório pedir), `--copyright` e `--creator`. A saída é um resumo em JSON. Ao abrir um banco criado antes da F06, o programa guarda uma cópia de segurança ao lado dele antes de atualizar.

Encerre com Ctrl+C no terminal. O banco guarda as decisões. Ao abrir um ensaio, o programa acha os rostos no próprio computador e guarda só os retângulos, sem identificar ninguém. O detector já vem junto: [OpenCV](https://opencv.org) (Apache 2.0, licenças de terceiros em `cv2/LICENSE-3RD-PARTY.txt`) e o modelo YuNet 2026may do OpenCV Zoo (MIT, em `fotolote/modelos/`). Nada é baixado enquanto o programa roda. O modelo foi treinado com fotos de uso não comercial: rever antes de vender o programa.

## Desenvolvimento

Execute na raiz, com uv instalado. Node.js é usado nos testes da tela; o aplicativo dispensa Node.js.

```sh
uv sync --frozen
uv run --frozen python -m harness preflight
uv run --frozen python -m harness brief
uv run --frozen python -m harness gate --rapido
uv run --frozen python -m harness gate
```

No Claude Code, `/lote L13` executa um lote. Consulte [sessão e retomada](docs/agentic/sessao.md), o [próximo lote](docs/agentic/lotes/L13.md) e o [QA das prévias](docs/qa/ferramentas.md). Para inventariar uma pasta, use `uv run --frozen python -m fotolote PASTA local/ensaio.json --session ensaio-01`, com um nome de saída novo. Os testes automáticos usam dados sintéticos. A aprovação das imagens depende da fotógrafa.
