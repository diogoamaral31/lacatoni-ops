#!/usr/bin/env bash
# Cópia do armazém de ficheiros (MIME, anexos, maquetes, PDFs). Endereçado por conteúdo e imutável,
# por isso só se copiam os ficheiros novos e nunca se apaga nada no destino.
# Uso: copia_objetos.sh <armazem> <destino>
set -euo pipefail
rsync -a --ignore-existing --exclude '*.tmp' "${1:?armazém}/" "${2:?destino}/"
