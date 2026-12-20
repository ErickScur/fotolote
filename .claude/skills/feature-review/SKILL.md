---
name: feature-review
description: Solicitar revisão independente de uma ficha e tratar achados antes do fechamento.
---

# feature-review

Siga o ritmo de revisão de docs/agentic/sessao.md. Faça uma única revisão independente por ficha, em agente novo e somente leitura. Envie escopo, arquivos alterados inclusive os não rastreados, critérios da ficha, riscos e checks realizados. Peça inspeção adversarial com reprodução de privacidade, sobrescrita, caminhos, retomada, cobertura, desempenho e consistência de cor. Proíba delegação aninhada. Peça também a lista do que foi conferido sem defeito e do que não foi testado e, quando o achado for um limite de qualidade, o trecho que limita com protótipo e números. Código que usa rede, baixa ou executa arquivo recebe revisão de segurança própria. Se a ficha tiver tela, rode em paralelo uma verificação no navegador com fotos sintéticas. Registre achados por gravidade, linha, impacto e teste.

Corrija em um único ciclo, com teste de regressão, só achado crítico ou alto e médio que envolva perda ou sobrescrita de arquivo, privacidade ou aprovação errada: registre repair e volte a red, build e verify. Anote os demais na ficha como pendência. Depois do reparo não peça nova revisão: confira o diff e rode o gate. Segunda revisão só se o reparo tocou escrita de arquivos, migração de banco ou concorrência, e limitada a esse diff. Registre review citando a revisão efetiva e o que ficou pendente. Se não houver revisor disponível, declarar bloqueio. Aceite da fotógrafa permanece separado e não trava a fila.
