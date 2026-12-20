# Instalar o Fotolote no Windows

Este guia é para quem vai usar o programa. Não precisa de Python, de Git nem de senha de administrador.

## 1. Baixar

1. Abra a página das versões: `https://github.com/ErickScur/fotolote/releases/latest` (o endereço certo vem junto com o convite; ele é o mesmo para sempre).
2. Em **Assets** (arquivos), clique em `Fotolote-Setup-X.Y.Z.exe`. O `X.Y.Z` é o número da versão, por exemplo `0.1.0`.
3. Espere terminar. O arquivo vai para a pasta **Downloads**.

## 2. Instalar

1. Dê dois cliques em `Fotolote-Setup-X.Y.Z.exe`.
2. Na primeira vez o Windows mostra uma tela azul: **"O Windows protegeu o computador"**. Isso acontece porque o programa ainda não tem assinatura paga da Microsoft. Não significa que há um problema.
   1. Clique em **Mais informações**.
   2. Clique em **Executar assim mesmo**.
3. Clique em **Avançar** e depois em **Instalar**. Deixe marcada a opção do atalho na Área de Trabalho.
4. No fim, clique em **Concluir**. O Fotolote abre sozinho.

O programa fica em `%LOCALAPPDATA%\Programs\Fotolote` (só para o seu usuário do Windows).

Se o antivírus do Windows (Defender) avisar algo, escolha manter o arquivo e avise quem cuida do programa.

## 3. Abrir no dia a dia

Dê dois cliques no ícone **Fotolote** da Área de Trabalho (ou procure por "Fotolote" no menu Iniciar). Se você clicar de novo com o programa já aberto, ele só traz a janela que já existe.

## 4. Onde ficam os seus dados

Os ensaios, os ajustes, as prévias e os registros ficam em `%LOCALAPPDATA%\Fotolote`. Para abrir essa pasta: aperte as teclas **Windows + R**, digite `%LOCALAPPDATA%\Fotolote` e aperte Enter.

- Suas **fotos originais nunca são mexidas**, nem copiadas para essa pasta.
- Atualizar ou reinstalar o programa **não apaga** esses dados.

## 5. Atualizar

Ao abrir, o programa pergunta, uma única vez, qual é a versão mais nova (não envia foto nem nenhuma informação sua). Se houver versão nova, aparece um aviso no alto da tela: **"Há uma versão nova (X.Y.Z). Atualizar agora?"**.

- **Atualizar**: baixa, confere o arquivo, fecha o programa, instala e abre de novo. Não atualiza se houver gravação ou fila em andamento; espere terminar.
- **Depois**: o aviso some até a próxima vez que você abrir.

Para desligar a procura, abra **Cuidar deste ensaio e do computador** no passo 1 e desmarque **Procurar versão nova ao abrir**.

Atualizar à mão também funciona: baixe o instalador novo (passo 1) e abra por cima. Os dados continuam lá.

Se uma versão nova der problema, a anterior fica guardada em `%LOCALAPPDATA%\Fotolote\atualizacoes`: dê dois cliques no instalador antigo para voltar. Peça ajuda antes, porque uma versão mais antiga pode não abrir um ensaio que a versão nova já atualizou.

## 6. Desinstalar

1. Abra **Configurações** do Windows, depois **Aplicativos**, **Aplicativos instalados**.
2. Procure **Fotolote** e escolha **Desinstalar**.
3. O programa pergunta se quer apagar também os ensaios, os ajustes e as prévias. A resposta que já vem marcada é **Não**: os dados ficam guardados para uma futura instalação. As fotos originais nunca são apagadas.

## 7. Pedir ajuda: pacote de diagnóstico

Se algo não funcionar:

1. No passo 1, abra **Cuidar deste ensaio e do computador**.
2. Em **Algo não funcionou?**, clique em **Gerar pacote de diagnóstico**.
3. O programa mostra onde o arquivo foi gravado (na pasta `diagnosticos`, dentro de `%LOCALAPPDATA%\Fotolote`). Envie esse arquivo para quem cuida do programa.

O pacote não leva fotos, nomes de pastas ou de arquivos, nem o seu nome. Nada é enviado pela internet: você escolhe se manda.

Se o programa nem abrir, ele mostra uma janela dizendo isso e onde ficam os registros: a pasta `%LOCALAPPDATA%\Fotolote\logs`.
