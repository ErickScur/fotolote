# Regras para executores e revisores

[Protocolo](sessao.md) · [Retrospectiva L04 e L05](retro/L04-L05.md)

O coordenador envia este arquivo a todo subagente, junto com a ficha e a lista de arquivos. Valem para executores e, no que couber, para revisores.

## Sempre

1. Python só por `uv run --frozen python ...`. Testes: `uv run --frozen python -m pytest -q CAMINHO`. Tela sem navegador: `node --test tests/review_ui.test.cjs`.
2. Teste primeiro. Rode e confirme que falha pelo motivo esperado, e relate o vermelho **por item**. Se o conserto veio antes do teste em algum item, diga qual.
3. Só fotos sintéticas nos testes automáticos. Sem rede, sem telemetria, sem envio de imagem. Originais somente leitura.
4. Sem dependência nova, salvo autorização escrita no pedido.
5. Sem subagentes. Não edite `docs/` nem `local/harness/` e não registre etapas no diário, salvo o que o pedido listar.
6. Git é do coordenador: nada de commit, envio, guardar ou descartar alterações, trocar de ramo ou voltar o histórico. Nada de apagar pastas em bloco. Para descartar algo, use pasta nova.
7. Arquivos temporários só na pasta de rascunho indicada no pedido. Nunca na pasta temporária do sistema nem na árvore do projeto. Ferramenta que só grava dentro do projeto: use uma pasta em `local/` e mova depois.
8. Texto de tela em português simples, sem jargão. Erro nunca mostra caminho absoluto nem rastro. Nada de EXIF completo, nome de pessoa ou caminho privado em registro.
9. Linhas até 100 colunas. `ruff check` e `ruff format --check` limpos. Cobertura de ramos acima de 80%.

## Com outros executores na mesma árvore

1. Mexa só nos arquivos e regiões do pedido. Em arquivo compartilhado: edição pontual, relendo o trecho imediatamente antes; nunca reescrever o arquivo; nunca reformatar. `ruff format` só nos seus arquivos e, em arquivo compartilhado, uma vez, no fim. Nunca no repositório inteiro.
2. Código novo em bloco marcado `NOME-BEGIN/END`, inclusive CSS e testes.
3. Teste alheio que falha por trabalho em andamento: liste no relatório, não conserte.
4. Migração de banco só por quem o pedido nomear.
5. Durante o trabalho rode só os seus testes. A suíte inteira, uma vez, no fim.
6. A pessoa responsável pode estar com o programa aberto. Encerre só o processo que você iniciou, em porta própria.

## Testes que valem no Windows e no macOS

1. Não simular pasta protegida mudando permissão POSIX. Não depender de `HOME` sem `USERPROFILE`, de `/tmp/x` como caminho completo nem de caractere que o Windows recusa em nome de pasta (`: ? * " < > |`).
2. Nenhum teste abre janela do sistema, navegador ou seletor de pasta de verdade. A variável `FOTOLOTE_SEM_JANELA` já é ligada em `tests/conftest.py`.
3. Teste que depende do sistema usa `sys.platform` com motivo escrito.
4. `pathlib` e `os.sep`, nunca barra fixa em caminho montado à mão.

## Foto sintética que o programa lê

JPEG precisa de perfil de cor embutido ou da marca sRGB no EXIF (`ColorSpace = 1`), além de fabricante e ISO. Sem isso entra como "Falha de leitura". Para grupos distintos, espaçar o horário de captura no EXIF. Um arquivo truncado serve para a falha de leitura de propósito.

## Verificação no navegador

Servidor próprio em porta livre, banco e cache novos na pasta de rascunho. Medir, não opinar: `document.documentElement.scrollHeight <= window.innerHeight`, retângulo do botão principal dentro da janela, console sem erros, pedidos de rede com falha. Conferir em 1280×720 e 1920×1080. Dizer o tamanho real que a janela alcançou.

## Relatório

Curto, em português: vermelho observado; o que mudou, por arquivo, com contratos públicos; números dos testes e do ruff; limites, dúvidas e o que não foi feito; o que foi provado e o que só outra máquina prova. Não declarar aceite visual, suporte a Windows nem desempenho em 2 mil fotos.

## Revisor

Somente leitura. Adversarial, com reprodução de cada achado em uma linha. Gravidade por achado. Quando apontar um limite de qualidade, localizar o trecho e, se der, trazer protótipo e números. Listar também o que foi conferido sem defeito e o que não foi testado. Sem elogios.
