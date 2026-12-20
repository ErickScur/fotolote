# Publicar uma versão do Fotolote

Para quem mantém o programa. Um instalador novo sai de uma etiqueta no Git; o GitHub monta e publica tudo sozinho.

## Antes da primeira vez

- O repositório é público no GitHub e o endereço está na constante `UPDATE_REPO` de `fotolote/update.py` (dono/repositório). Confirme que está igual ao repositório real e, se mudar, ajuste também o endereço em `docs/instalar-no-windows.md`.
- Em **Settings > Actions > General**, permita as Actions e deixe **Workflow permissions** em leitura (o fluxo pede escrita só no trabalho de publicar).
- Antes de tornar público: conferir que não há foto, banco, registro, caminho do computador de desenvolvimento, nome de cliente nem e-mail no repositório (ver F27).

## Passo a passo

1. **Subir a versão** em dois lugares, com o mesmo número `X.Y.Z`: `pyproject.toml` (`version`) e `fotolote/version.py` (`__version__`). Um teste confere que são iguais.
2. Opcional: escrever as notas para a usuária em `packaging/notas/X.Y.Z.md` (uma ou duas frases em português simples, sem formatação; aparecem no aviso de atualização). Sem esse arquivo, a Release leva um texto padrão.
3. Rodar tudo localmente: `uv run --frozen python -m harness verify` e `node --test tests/review_ui.test.cjs`.
4. Enviar para o `main` e esperar a verificação (Windows e macOS) ficar verde.
5. **Criar a etiqueta** com a letra `v` e o mesmo número, e enviar:

   ```
   git tag vX.Y.Z
   git push origin vX.Y.Z
   ```

   Etiquetas de pré-lançamento (`v0.2.0-rc1`) não são aceitas: a construção para se a etiqueta não for exatamente `v` + a versão do `pyproject.toml`. Para ensaiar sem publicar, use **Actions > Publicar versão > Run workflow** (só monta e testa; nada vira Release).

## O que a construção faz (`.github/workflows/release.yml`)

Numa máquina Windows do GitHub:

1. Confere que a etiqueta bate com `pyproject.toml` e `fotolote/version.py`.
2. Roda ruff, pytest e os testes da tela.
3. Congela o programa com PyInstaller (`packaging/fotolote.spec`, modo pasta, sem console).
4. **Teste de fumaça do congelado**: `Fotolote.exe --selftest PASTA` cria fotos sintéticas, um ensaio, uma prévia e grava 3 arquivos; o resultado fica em `resultado.json`.
5. Instala o Inno Setup (se a máquina não tiver) e compila `packaging/fotolote.iss` em `Fotolote-Setup-X.Y.Z.exe`.
6. Calcula o SHA-256 em `Fotolote-Setup-X.Y.Z.exe.sha256` (formato `hash  nome`).
7. Instala em silêncio, confere os atalhos, roda o `--selftest` do programa **instalado** e desinstala em silêncio.
8. Só então um segundo trabalho (único com permissão de escrita) cria a Release com o instalador, o arquivo de hash e as notas.

O atualizador do programa só aceita uma Release que tenha os dois arquivos com esses nomes.

## Conferir a Release

1. Em **Releases**, abrir a versão: devem existir `Fotolote-Setup-X.Y.Z.exe` e `Fotolote-Setup-X.Y.Z.exe.sha256`.
2. Baixar o instalador e conferir o hash no PowerShell: `(Get-FileHash .\Fotolote-Setup-X.Y.Z.exe).Hash` deve ser igual ao do arquivo `.sha256`.
3. Em um Windows de teste, instalar por cima da versão anterior e ver o aviso de atualização aparecer na versão antiga.

## Voltar atrás

- **Release com defeito**: marque como rascunho ou apague a Release. O atualizador ignora rascunhos e pré-lançamentos, e a "última Release" volta a ser a anterior. Depois publique um número novo corrigido (não reaproveite a etiqueta).
- **Etiqueta errada sem Release**: `git push origin :refs/tags/vX.Y.Z` e `git tag -d vX.Y.Z`.
- **Usuária com a versão ruim**: ela pode reinstalar o instalador antigo (fica em `%LOCALAPPDATA%\Fotolote\atualizacoes` ou na página da Release anterior). Atenção: o banco é migrado para frente; voltar a versão pode exigir restaurar a cópia do banco.

## Limites conhecidos

- Sem assinatura de código: o Windows mostra "O Windows protegeu o computador" na instalação (documentado em `docs/instalar-no-windows.md`).
- As ações do GitHub estão fixadas pela versão principal (por exemplo `actions/checkout@v4`). Fixar pelo código de commit é um endurecimento futuro.
- O Windows usa Python 3.13 na construção (o `rawpy` do `uv.lock` não tem pacote Windows para 3.14).
