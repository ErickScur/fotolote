---
name: publicar
description: Publicar uma versão do Fotolote com instalador, seguindo as travas do projeto. Só a pessoa chama.
argument-hint: 0.2.0
disable-model-invocation: true
---

# Publicar versão

Siga `docs/publicar-versao.md` do começo ao fim. Este comando autoriza preparar. Antes de cada ação que sai da máquina (push, merge no `main`, etiqueta), diga o que vai acontecer e peça o sim.

Travas: verificação do GitHub verde no Windows e no macOS para o mesmo commit do `main`; etiqueta publicada nunca se move nem se apaga; correção sai com número novo; conferir que não há foto, banco, registro nem dado pessoal novo no que será enviado.
