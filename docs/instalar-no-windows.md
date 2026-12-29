# Instalar o Fotolote no Windows

Este guia é para quem vai usar o programa. Não precisa de Python, de Git nem de senha de administrador.

## 1. Baixar

1. Abra a página das versões: `https://github.com/ErickScur/fotolote/releases/latest` (use sempre o endereço que veio no convite de quem cuida do programa; confira que ele começa com `https://github.com/ErickScur/fotolote`, porque outros endereços parecidos não são o programa).
2. Em **Assets** (arquivos), clique em `Fotolote-Setup-X.Y.Z.exe`. O `X.Y.Z` é o número da versão, por exemplo `0.1.0`.
3. Espere terminar. O arquivo vai para a pasta **Downloads**.

### Conferir se o arquivo veio inteiro (opcional)

Na mesma página há o arquivo `Fotolote-Setup-X.Y.Z.exe.sha256`, que guarda a "impressão digital" do instalador. Para conferir:

1. Abra o **PowerShell** (menu Iniciar, digite `PowerShell`).
2. Digite, trocando `X.Y.Z` pela versão (e ajustando o caminho se o arquivo não estiver em Downloads):

   ```
   Get-FileHash "$env:USERPROFILE\Downloads\Fotolote-Setup-X.Y.Z.exe" -Algorithm SHA256
   ```

3. O código da coluna **Hash** deve ser igual ao do arquivo `.sha256` (abra-o no Bloco de Notas; as letras podem estar em maiúscula ou minúscula).

Isso confirma que o arquivo não se corrompeu no caminho. Como o arquivo de conferência vem da mesma página, ele não prova sozinho que a página é a verdadeira: por isso vale usar só o endereço do convite.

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

- **Atualizar**: baixa, confere o arquivo, fecha o programa, instala e abre de novo. Não atualiza se houver gravação ou fila em andamento; espere terminar. Se o programa não conseguir fechar a tempo, a atualização desiste sozinha e nada é perdido: tente de novo mais tarde.
- **Depois**: o aviso some até a próxima vez que você abrir.

Para desligar a procura, abra **Cuidar deste ensaio e do computador** no passo 1 e desmarque **Procurar versão nova ao abrir**.

A atualização automática **não mostra** a tela azul do SmartScreen ("O Windows protegeu o computador"): ela só aparece quando você abre um instalador baixado pelo navegador. O programa confere o arquivo antes de instalar, mas, como o arquivo de conferência vem da mesma página de versões, isso protege contra arquivo corrompido, não contra uma conta de publicação invadida. Se preferir, desligue a procura (veja acima) e atualize só à mão.

Atualizar à mão também funciona: baixe o instalador novo (passo 1) e abra por cima. Os dados continuam lá.

### Voltar para a versão anterior

Se uma versão nova der problema, faça nesta ordem (peça ajuda a quem cuida do programa antes, se não tiver certeza):

1. **Feche o Fotolote** (se ele estiver aberto, o instalador pede para fechar).
2. Abra a pasta `%LOCALAPPDATA%\Fotolote\atualizacoes` (Windows + R, digite o caminho e Enter). As duas últimas versões baixadas ficam lá, como `Fotolote-Setup-X.Y.Z.exe`.
3. Dê dois cliques no instalador **da versão antiga** e siga os passos. Os dados não são apagados.
4. Quando a versão nova atualiza o formato de um ensaio, o programa guarda antes uma cópia do banco na pasta `%LOCALAPPDATA%\Fotolote`, com nome do tipo `sessoes.sqlite.v1.bak` (o número depois do `v` é a versão do formato antigo; pode haver `.v1.2.bak` se existir mais de uma). Uma versão antiga **não abre** o banco já atualizado. Então, com o programa fechado: renomeie `sessoes.sqlite` para `sessoes.sqlite.novo` (não apague) e copie a cópia `sessoes.sqlite.vN.bak` com o nome `sessoes.sqlite`. O que foi feito depois da atualização nos ensaios fica no `.novo`; as fotos originais nunca foram mexidas.
5. Abra o Fotolote e confira os ensaios.

A atualização automática pode oferecer de novo a versão que deu problema: desligue **Procurar versão nova ao abrir** até a correção sair.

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

## 8. Se o programa estiver lento

O Fotolote não muda a energia do computador sozinho. Vale conferir:

1. **Ligue o computador na tomada.** Na bateria, o Windows costuma segurar o processador.
2. Em **Configurações**, **Sistema**, **Energia e bateria**, veja o **Modo de energia**. **Melhor desempenho** deixa o programa mais rápido e gasta mais bateria.
3. Abra o **Painel de Controle**, **Opções de Energia**, clique em **Alterar configurações do plano** e depois em **Alterar configurações de energia avançadas**.
4. Abra **Gerenciamento de energia do processador** e olhe **Estado máximo do processador**. Menos de 100% impede o processador de acelerar.

Se quiser mudar para 100%, saiba que o computador pode esquentar mais e fazer mais barulho. Anote o valor de antes para poder voltar.
