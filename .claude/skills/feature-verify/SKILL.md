---
name: feature-verify
description: Verificar formatação, lint, testes, cobertura e evidências específicas da ficha.
---

# feature-verify

Leia docs/qa/protocolo.md e os critérios da ficha. Confira git status e diff inclusive arquivos novos. Execute os testes específicos, integração real e jornada aplicável, sem enviar imagens. Para saídas renderizadas, consulte as skills photo-test, photo-compare e photo-benchmark conforme o caso. Não trocar prova do motor por teste de leitura. Verifique ausência de mídia e dados privados no Git.

No lote, uv run --frozen python -m harness record Fxx verify "evidência da ficha" executa o gate completo antes de gravar. Fora do lote, uv run --frozen python -m harness verify. Exigir lint, formato, pytest e cobertura mínima de 80%. Reporte comandos, ambiente e limites. O gate inclui os cenários de tela quando o Node existe. Depois do envio, a verificação do GitHub roda a mesma suíte no Windows e no macOS: só declarar que passa no Windows com essa evidência. Erro de gate mantém a etapa aberta, não reduza o limiar nem o conjunto de testes para publicar mais rápido. Aceite visual e Windows exigem evidência própria.
