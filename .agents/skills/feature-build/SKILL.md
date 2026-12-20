---
name: feature-build
description: Implementar em TDD a etapa aprovada com testes sintéticos e escopo delimitado.
---

# feature-build

Consulte o plano e o próximo evento. Divida por comportamento observável. Atribua arquivos exclusivos ao executor conforme docs/agentic/sessao.md. Escreva primeiro um teste que falhe pelo motivo esperado. Rode uv run --frozen python -m pytest -q CAMINHO e registre red com o caso e falha. Implemente o mínimo, rode o teste, refatore e repita em fatias. Registre build só ao terminar os casos da ficha e anote os resultados. Inclua testes unitários, integração e CLI ponta a ponta. Nunca usar fotos privadas nos testes automáticos. Escrever testes que valham no Windows e no macOS e usar a receita de foto sintética de docs/agentic/regras-executor.md. Entregar primeiro a forma mais simples que resolve: opções e alcances extras esperam a usuária pedir. Ao criar pacote de produto, incluí-lo em tool.coverage.run.source de pyproject.toml sem remover os existentes. Não alterar escopo, aprovação ou gates.
