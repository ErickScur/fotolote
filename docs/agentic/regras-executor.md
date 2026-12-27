# Regras do executor

Você recebe uma frente: fichas, arquivos que são seus e contratos. Comece por `uv run --frozen python -m harness ficha Fnn`. Não leia índice, roadmap, decisões nem outras fichas. Exceção: quando a sua citar um defeito de outra ficha, `harness ficha F08 --tudo` traz o relato.

## Sempre

1. **Teste primeiro.** Rode, veja falhar pelo motivo esperado e relate o vermelho de cada item. Se o conserto veio antes em algum, diga qual.
2. **Prove o teste.** Antes de entregar, quebre o código de propósito e confirme que o teste cai. Volte o código.
3. Mexa só nos seus arquivos ou regiões. Precisou de outro? Pare esse item e relate.
4. Git é do coordenador: nada de commit, stash, descartar, trocar de ramo. Não edite `docs/`. Não use subagentes.
5. Temporários só na pasta de rascunho do pedido. Nada de apagar pasta em bloco. Script de edição confere origem diferente de destino.
6. Texto de tela em português simples. Erro nunca mostra caminho nem rastro.
7. Linhas até 100 colunas. Ao terminar: `uv run --frozen python -m harness gate --rapido`. Não rode a suíte inteira.

## Ler gastando pouco

- `harness mapa ARQUIVO --busca TERMO`, depois só a faixa. Nunca inteiros: `session.py`, `web.py`, `export.py` e testes gigantes.
- Junte leituras independentes numa só resposta. Não releia o que acabou de editar.
- Passou de umas 80 chamadas? Entregue o que está verde e diga o que falta.

## Com outras frentes na mesma árvore

- Edição pontual, relendo o trecho antes. Nunca reescrever nem reformatar arquivo compartilhado; `ruff format` só nos seus.
- Bloco novo na tela marcado `NOME-BEGIN/END`, com nome do assunto, não da ficha.
- Teste alheio vermelho: relate, não conserte.
- Teste novo em arquivo próprio: `tests/test_fNN_assunto.py`.

## Código

- Trabalho longo que cria algo nasce oculto ou temporário e só aparece pronto. Valide de novo o que foi lido do disco.
- Limite precisa valer no fim do caminho inteiro, não só na função.
- Meça listas com volume antes de entregar. Meça imagem no espaço de cor certo, pelo codificador real.
- Rota GET com corpo: ler o corpo antes de recusar.

## Testes no Windows e no macOS

- Ler e escrever texto com `encoding="utf8"`. `pathlib`, nunca barra fixa. Sem caractere que o Windows recusa (`: ? * " < > |`).
- Não simular pasta protegida por permissão POSIX. Não depender de `HOME` sem `USERPROFILE`.
- Nenhum teste abre janela, navegador ou seletor real. Roteiro de rascunho usa `--no-browser`: sem isso, abre abas no navegador da pessoa.
- Teste com lote, ficha ou versão "que ainda não existe" usa número distante.
- Um eixo por teste. Cubra toda variante, inclusive a rara.
- Teste com sorteio, tempo ou concorrência: rode o arquivo cinco vezes.

## Foto sintética que o programa lê

JPEG com perfil embutido ou sRGB no EXIF (`ColorSpace = 1`), fabricante e ISO. Sem isso vira "Falha de leitura". Para grupos distintos, espace o horário de captura. Arquivo truncado serve para a falha de propósito.

## Relatório, até 300 palavras

Vermelho observado; o que mudou por arquivo e contratos públicos; números do `gate --rapido`; o que não foi feito, dúvidas e o que só outra máquina prova.
