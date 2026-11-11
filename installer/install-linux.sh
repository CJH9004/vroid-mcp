#!/usr/bin/env bash
# Lance l'installeur Linux (même dossier que ce script).
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
    echo "ERREUR : python3 est requis pour installer VRoid MCP Bridge." >&2
    exit 1
fi
exec "$PY" "$HERE/install_linux.py" "$@"
