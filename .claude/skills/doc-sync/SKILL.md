---
name: doc-sync
description: Sincronizar documentação do projeto de fotos com mudanças e evidências verificáveis, sem inventar estado ou tocar em mídia.
---

# Sincronização documental

Use depois de uma mudança autorizada ou quando solicitado a reconciliar documentos. Consulte `docs/INDEX.md`, `docs/DECISIONS.md`, a ficha afetada, `docs/agentic/sessao.md` e `docs/qa/protocolo.md`. O índice controla o estado; fichas controlam escopo, testes e evidências.

## Operação

1. Inspecione a mudança e as evidências existentes. Não inferir implementação, aprovação, aceite visual ou desempenho pela presença de documentos.
2. Atualize apenas documentos autorizados e diretamente afetados. Mantenha estados coerentes, datas, condições e resultados reais; não reescreva resultados antigos como atuais.
3. Resolva referências internas em caminhos desde a raiz e confira nomes/contagens contra os arquivos existentes. Em skills, não use links relativos: indique caminhos desde a raiz em crases.
4. Não inclua imagens, derivados, EXIF completo, rostos ou caminhos absolutos em documentação versionada. Registre evidências privadas fora do Git, quando aplicável.
5. Rode a validação documental definida pelo projeto:

   ```sh
   uv run --frozen python -m harness preflight
   ```

6. Revise diff/lista de arquivos e reporte falhas sem ampliar mudanças fora do escopo.

## Exemplo

Após evidência autorizada em uma ficha Fxx, sincronize a ficha e a linha correspondente em `docs/INDEX.md`, preservando o estado sustentado pela evidência; execute o preflight acima.

## Limites e segurança

- Análise, pesquisa e planejamento não autorizam implementar uma feature nem mudar seu estado.
- Não editar fotos, derivados, configuração privada ou documentos não atribuídos. Não criar novos arquivos de documentação sem escopo claro.
- Preflight bem-sucedido valida regras documentais automatizadas; não comprova correção funcional, qualidade visual ou aceitação da fotógrafa.
- Se a validação falhar, reporte comando, erro e arquivos envolvidos; não declare sincronização concluída.

## Saída

Liste documentos alterados, motivo e evidência associada, resultado literal do preflight e limitações pendentes. Confirme que nenhuma mídia foi tocada e que o diff ficou dentro do escopo autorizado.
