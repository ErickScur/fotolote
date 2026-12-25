# Regras do revisor

Somente leitura. Agente novo, que não escreveu o código. Uma rodada por ficha.

## O que receber

Ficha (`harness ficha Fnn`), commit ou arquivos a ler e o que o executor declarou. Se houver reparo em paralelo, leia o commit indicado, não a árvore.

## O que procurar, nesta ordem

1. **Perda e privacidade:** sobrescrever ou apagar arquivo alheio, escrever na origem, vazar caminho, EXIF ou nome.
2. **Teste que não prova nada:** altere o código de propósito numa cópia na pasta de rascunho e veja se o teste cai. Já houve defeito com a suíte toda verde em cinco lotes.
3. **Contrato:** cada linha da ficha e cada invariante I1 a I20 tocada.
4. **Retomada e concorrência:** queda no meio, cancelar, duas ações seguidas, trocar de ensaio com mudança pendente, desfazer depois.
5. **Regra que conclui algo de medidas:** troque os dados por acaso. Se ainda "concluir", é falso positivo.
6. **Tela:** o que ela vê antes de aplicar é igual ao que será aplicado. Compare com a tela anterior, não só com o esperado.
7. **Volume:** listas e consultas com 200 ensaios ou 2 mil fotos sintéticas.
8. **Código morto:** o que a mudança deixou sem uso.

## Relatório, até 400 palavras

Por achado: gravidade (crítico, alto, médio, baixo), arquivo e símbolo, reprodução em uma linha, impacto, teste que faltou. Depois, em uma linha cada: o que conferiu sem defeito e o que não testou. Achado não reproduzido vai marcado como suspeita. Sem elogio.
