"""Déclare (ou retire) le serveur MCP "vroid" dans un fichier de configuration Claude.

    python register_mcp.py <config.json> <python.exe> <vroid_mcp.py> [--env KEY=VALUE ...]
    python register_mcp.py --remove <config.json>

Fonctionne pour ~/.claude.json (Claude Code), claude_desktop_config.json (Claude Desktop)
et les configurations Linux de Claude Desktop. Le fichier est sauvegardé
(.bak-vroidmcp) avant modification ; le reste de son contenu est conservé.

Le serveur est lancé avec -X utf8 -E -s : UTF-8 imposé, variables PYTHON* ignorées et
site-packages utilisateur désactivé. Les variables VROID_* (préfixe Proton, cache) sont
transmises via le bloc "env" de l'entrée MCP.
"""
import argparse
import json
import os
import shutil
import sys

# Isolation du Python local : aucune dépendance à l'environnement de la machine.
PYFLAGS = ["-X", "utf8", "-E", "-s"]


def parse_env(values):
    env = {}
    for item in values or []:
        if "=" not in item:
            raise SystemExit(f"--env attend KEY=VALUE, reçu : {item}")
        key, value = item.split("=", 1)
        if not key.strip():
            raise SystemExit(f"clé --env vide : {item}")
        env[key.strip()] = value
    return env


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("python", nargs="?")
    ap.add_argument("server", nargs="?")
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--env", action="append", default=[], metavar="KEY=VALUE")
    args = ap.parse_args()
    path = args.path
    data = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text) if text.strip() else {}
        shutil.copy2(path, path + ".bak-vroidmcp")
    elif args.remove:
        return
    servers = data.setdefault("mcpServers", {})
    if args.remove:
        if servers.pop("vroid", None) is None:
            print(f"  {path} : rien à retirer")
            return
    else:
        if not args.python or not args.server:
            raise SystemExit("python et server sont requis pour déclarer le serveur")
        entry = {"command": args.python, "args": PYFLAGS + [args.server], "env": parse_env(args.env)}
        if os.path.basename(path) == ".claude.json":
            entry = {"type": "stdio", **entry}
        servers["vroid"] = entry
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    print(f"  {path} : serveur vroid {'retiré' if args.remove else 'déclaré'}")


if __name__ == "__main__":
    main()
