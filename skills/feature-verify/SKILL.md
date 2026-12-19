---
name: feature-verify
description: Verificar formatação, lint, testes, cobertura e evidências específicas da ficha.
---

# feature-verify

Leia docs/qa/protocolo.md e os critérios da ficha. Confira git status e diff inclusive arquivos novos. Execute os testes específicos, integração real e jornada aplicável, sem enviar imagens. Para saídas renderizadas, consulte as skills photo-test, photo-compare e photo-benchmark conforme o caso. Não trocar prova do motor por teste de leitura. Verifique ausência de mídia e dados privados no Git.

No lote, uv run --frozen python -m harness record Fxx verify "evidência da ficha" executa o gate completo antes de gravar. Fora do lote, uv run --frozen python -m harness verify. Exigir lint, formato, pytest e cobertura mínima de 80%. Reporte comandos, ambiente e limites. Erro de gate mantém a etapa aberta, não reduza o limiar. Aceite visual e Windows exigem evidência própria.
