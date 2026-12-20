# Publicar uma versão do Fotolote

Para quem mantém o programa. Um instalador novo sai de uma etiqueta no Git; o GitHub monta e publica tudo sozinho.

## Antes da primeira vez

- O repositório é público no GitHub e o endereço está na constante `UPDATE_REPO` de `fotolote/update.py` (dono/repositório). Confirme que está igual ao repositório real e, se mudar, ajuste também o endereço em `docs/instalar-no-windows.md`.
- Ligue as proteções da seção **Configurações do repositório que só o dono liga** (abaixo) antes da primeira etiqueta pública.
- Em **Settings > Actions > General**, permita as Actions e deixe **Workflow permissions** em leitura (o fluxo pede escrita só no trabalho de publicar).
- A consulta do programa usa o número do repositório (`UPDATE_REPO_ID` em `fotolote/update.py`, hoje `1504634760`), não o nome: renomear o repositório não quebra a atualização, mas recriá-lo muda o número e exige uma versão nova do programa. Os arquivos só são aceitos se o endereço começar por `https://github.com/ErickScur/fotolote/releases/download/` (`DOWNLOAD_PREFIX`); se o dono ou o nome mudar, ajuste as duas constantes.
- Antes de tornar público: conferir que não há foto, banco, registro, caminho do computador de desenvolvimento, nome de cliente nem e-mail no repositório (ver F27).

## Passo a passo

1. **Subir a versão** em dois lugares, com o mesmo número `X.Y.Z`: `pyproject.toml` (`version`) e `fotolote/version.py` (`__version__`). Um teste confere que são iguais.
2. Opcional: escrever as notas para a usuária em `packaging/notas/X.Y.Z.md` (uma ou duas frases em português simples, sem formatação; aparecem no aviso de atualização). Sem esse arquivo, a Release leva um texto padrão.
3. Rodar tudo localmente: `uv run --frozen python -m harness verify` e `node --test tests/review_ui.test.cjs`.
4. Enviar para o `main` e esperar a verificação (Windows e macOS) ficar **verde**. A publicação só acontece se a etiqueta apontar para um commit que está no `main` **e** cuja "Verificação" terminou em sucesso nas duas plataformas.
5. **Criar a etiqueta** com a letra `v` e o mesmo número, e enviar:

   ```
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```

   Etiquetas de pré-lançamento (`v0.2.0-rc1`) não são aceitas: a construção para se a etiqueta não for exatamente `v` + a versão do `pyproject.toml`. Para ensaiar sem publicar, use **Actions > Publicar versão > Run workflow** (só monta e testa; nada vira Release).

## O que a construção faz (`.github/workflows/release.yml`)

Numa máquina Windows do GitHub:

1. Confere que a etiqueta bate com `pyproject.toml` e `fotolote/version.py`.
2. Roda a verificação completa no Windows (ruff, formato, pytest com cobertura mínima e os testes da tela). Leva cerca de 15 minutos. Só a execução manual (que nunca publica) pode pular.
3. Congela o programa com PyInstaller (`packaging/fotolote.spec`, modo pasta, sem console).
4. **Teste de fumaça do congelado**: `Fotolote.exe --selftest PASTA` cria fotos sintéticas, um ensaio, uma prévia e grava 3 arquivos; o resultado fica em `resultado.json`.
5. Instala o Inno Setup (se a máquina não tiver) e compila `packaging/fotolote.iss` em `Fotolote-Setup-X.Y.Z.exe`.
6. Calcula o SHA-256 em `Fotolote-Setup-X.Y.Z.exe.sha256` (formato `hash  nome`).
7. Instala em silêncio, confere os atalhos, roda o `--selftest` do programa **instalado** e desinstala em silêncio.
8. Só então um segundo trabalho (único com permissão de escrita; só roda em envio de etiqueta, nunca na execução manual) confere que o commit da etiqueta está no `main`, espera até cerca de 30 minutos pela "Verificação" (`ci.yml`) do mesmo commit e exige sucesso, recusa etiqueta que já tenha Release e então cria a Release com o instalador, o arquivo de hash e as notas. Se a Verificação do commit foi cancelada (um envio novo ao `main` cancela a anterior), rode-a de novo em **Actions > Verificação > Re-run all jobs** e, quando ficar verde, rode também de novo o fluxo **Publicar versão** da etiqueta (sem mover a etiqueta).

O atualizador do programa só aceita uma Release que tenha os dois arquivos com esses nomes.

## Conferir a Release

1. Em **Releases**, abrir a versão: devem existir `Fotolote-Setup-X.Y.Z.exe` e `Fotolote-Setup-X.Y.Z.exe.sha256`.
2. Baixar o instalador e conferir o hash no PowerShell: `(Get-FileHash .\Fotolote-Setup-X.Y.Z.exe).Hash` deve ser igual ao do arquivo `.sha256`.
3. Em um Windows de teste, instalar por cima da versão anterior e ver o aviso de atualização aparecer na versão antiga.

## Regras das etiquetas e das versões

- **Etiqueta publicada nunca é movida nem apagada.** Para corrigir qualquer coisa, publique um número novo.
- A publicação exige a "Verificação" verde do **mesmo commit** no `main`.
- **Não há como revogar** uma versão já instalada: o programa só sabe procurar uma versão mais nova. Se uma versão sair com defeito, a saída é publicar outra, maior, com a correção.
- A publicação nunca sobrescreve: se a etiqueta já tem Release, o fluxo para.

## O que o SHA-256 protege (e o que não)

O arquivo `.sha256` vem da **mesma Release** do instalador. Ele protege contra arquivo corrompido ou incompleto. **Não protege** contra uma conta do GitHub invadida ou uma Release adulterada, porque quem troca o instalador troca também o arquivo de hash. A proteção de verdade está em: conta do dono com **autenticação em dois fatores**, regras de etiqueta, **Releases imutáveis** e, no futuro, **assinatura de código** (ainda não existe). A atualização automática não mostra a tela do SmartScreen.

## Configurações do repositório que só o dono liga

Isto não é feito pelo código; faça uma vez no site do GitHub (Settings do repositório `ErickScur/fotolote`):

1. **Conta**: ligue a autenticação em dois fatores (foto de perfil > Settings > Password and authentication > Two-factor authentication).
2. **Ruleset para etiquetas**: Settings > Rules > Rulesets > New ruleset > **New tag ruleset**. Nome `etiquetas-v`; Enforcement **Active**; em Target tags, adicione o padrão `v*`; marque **Restrict updates** e **Restrict deletions** (e **Restrict creations** se só o dono puder criar etiquetas, sem lista de exceções além dele).
3. **Ruleset para o `main`**: New ruleset > **New branch ruleset**; Target `main` (Default branch); marque **Require status checks to pass** e adicione as verificações `Verificar (windows-latest)` e `Verificar (macos-latest)` (aparecem depois da primeira execução do fluxo "Verificação"); marque **Block force pushes** e **Restrict deletions**.
4. **Immutable releases**: Settings > General > Releases > ligue **Enable release immutability**. Depois disso, uma Release publicada não pode ter arquivos trocados nem a etiqueta movida. (Ligue antes da primeira Release que precise dessa garantia; as Releases já publicadas não ficam imutáveis retroativamente.)
5. **Actions fixadas por commit**: Settings > Actions > General > Policies > marque **Require actions to be pinned to a full-length commit SHA**. Os fluxos já usam o código completo do commit (com a versão no comentário) e o Dependabot (`.github/dependabot.yml`) propõe as atualizações toda semana.
6. Confira em Settings > Actions > General que **Workflow permissions** está em **Read repository contents** e que o "Fork pull request workflows" exige aprovação.

## Voltar atrás

- **Release com defeito**: publique um número novo corrigido (não reaproveite a etiqueta, não apague a Release). Quem já instalou a versão ruim só recebe a correção quando o programa procurar de novo.
- **Etiqueta errada sem Release** (o fluxo parou antes de publicar, por exemplo por Verificação vermelha): a etiqueta só pode ser removida se não houver Release e se o ruleset permitir; o caminho limpo é corrigir no `main` e usar o número seguinte.
- **Usuária com a versão ruim**: o passo a passo para voltar está em `docs/instalar-no-windows.md` (instalador antigo guardado em `%LOCALAPPDATA%\Fotolote\atualizacoes` e a cópia `sessoes.sqlite.vN.bak` do banco).

## Limites conhecidos

- Sem assinatura de código: o Windows mostra "O Windows protegeu o computador" na instalação (documentado em `docs/instalar-no-windows.md`).
- As ações do GitHub estão fixadas pelo código completo do commit, com a versão no comentário; o Dependabot propõe as atualizações. O Inno Setup tem versão fixa (`choco install innosetup --version=...`).
- Se o programa sem Edge (navegador padrão) ficar sem a página aberta por cerca de 10 minutos, ele encerra sozinho (ainda não mexe se houver gravação).
- Sem assinatura de código e sem revogação: ver "O que o SHA-256 protege".
- O Windows usa Python 3.13 na construção (o `rawpy` do `uv.lock` não tem pacote Windows para 3.14).
