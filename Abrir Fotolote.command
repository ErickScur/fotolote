#!/bin/bash
cd "$(dirname "$0")" || exit 1
if [ -x ".venv/bin/python" ]; then
    exec ".venv/bin/python" -m fotolote.launcher
fi
echo "O Fotolote ainda não foi preparado neste computador."
echo "Peça a quem instalou o programa para preparar o ambiente e tente de novo."
read -r -p "Pressione Enter para fechar."
