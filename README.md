# Edição inicial em lote

Projeto local para preparar ensaios de aproximadamente 2 mil fotos no Windows e macOS. A fotógrafa escolhe uma pasta, confere algumas imagens representativas, aprova a base de cada cena e revisa as exceções. Pode voltar a qualquer original. Sem plugin ou serviço remoto.

**L01 em validação.** O [inventário por linha de comando](docs/features/F01.md) já está disponível. Consulte o [levantamento dos 47 arquivos](docs/analise/README.md) ou a [fila de entregas](docs/INDEX.md).

- [Roadmap ampliado e exemplos de presets](docs/roadmap.md)
- [Pesquisa da Paleta do Bruxo](docs/pesquisa/paleta-do-bruxo.md)
- [Oito outras ferramentas e experimento com 22 fotos](docs/pesquisa/comparativo.md)
- [Experiência da fotógrafa](docs/VISION.md)
- [Arquitetura e pesquisa de tecnologias](docs/arquitetura.md)
- [Decisões e dúvidas](docs/DECISIONS.md)
- [Validação em ensaios reais](docs/qa/protocolo.md)
- [Instruções para agentes](AGENTS.md)

## Avaliar o primeiro lote

Nesta máquina, abra `local/L01/galeria/index.html` para comparar cinco revelações do NEF 3313 e dois controles JPEG com as referências. O [relatório F02](docs/features/F02.md) explica as receitas, os tempos, os limites e a reprodução. O [inventário F01](docs/features/F01.md) explica os pares e conflitos. A pasta privada fica fora do Git. O piloto completo ainda depende de revisão e exportação.

## Desenvolvimento

Execute na raiz com Python e uv. Para inventariar, substitua PASTA e escolha um nome de saída novo.

```sh
uv sync --frozen
uv run --frozen python -m harness preflight
uv run --frozen python -m harness brief
uv run --frozen python -m harness verify
uv run --frozen python -m fotolote PASTA local/ensaio.json --session ensaio-01
```

Consulte [comandos, skills e retomada](docs/agentic/sessao.md), [escopo L01](docs/agentic/lotes/L01.md) e [QA das prévias](docs/qa/ferramentas.md). Os testes automáticos usam dados sintéticos. A aprovação das imagens depende da fotógrafa.
