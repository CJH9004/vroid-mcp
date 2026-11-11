#!/usr/bin/env python3
"""Installe le pont MCP VRoid Studio sous Linux, avec VRoid lancé par Steam Proton.

Le jeu et le plugin BepInEx restent dans le préfixe Proton ; le serveur MCP, Python
et l'assistant restent natifs sous Linux. Le script :

1. trouve VRoid Studio et son préfixe Proton dans les bibliothèques Steam ;
2. installe BepInEx 6 IL2CPP (téléchargé et vérifié) et le plugin VRoidMcpBridge ;
3. copie le serveur MCP dans ~/.local/share/VRoidMcp et prépare Python/numpy/Pillow ;
4. déclare le serveur dans Claude Code / Claude Desktop et DeepSeek Harness ;
5. affiche (ou pose avec --set-launch-options) l'option de lancement Steam
   WINEDLLOVERRIDES="winhttp=n,b" %command%.

Exemples :
    ./install-linux.sh
    ./install-linux.sh --game-dir "/home/moi/.local/share/Steam/steamapps/common/VRoid Studio"
    ./install-linux.sh --set-launch-options
    ./install-linux.sh --uninstall --remove-data
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

APP_ID = "1486350"
GAME_DIR_NAMES = ("VRoid Studio", "VRoidStudio")
BIE_VERSION = "6.0.0-be.791"
BIE_URL = ("https://builds.bepinex.dev/projects/bepinex_be/791/"
           "BepInEx-Unity.IL2CPP-win-x64-6.0.0-be.791%2Bb782da4.zip")
BIE_SHA256 = "bb1c510909b69522733791f3a0817a487379a52da6468a492f1c9c19b3ec6f9a"
BIE_FILES = ("BepInEx", "dotnet", "winhttp.dll", "doorstop_config.ini",
             ".doorstop_version", "changelog.txt")
LAUNCH_ENV = 'WINEDLLOVERRIDES="winhttp=n,b"'
LAUNCH_VALUE = LAUNCH_ENV + " %command%"

HERE = Path(__file__).resolve().parent
PACKAGE = HERE
for _cand in (HERE, HERE.parent):
    if (_cand / "mcp_server" / "vroid_mcp.py").is_file():
        PACKAGE = _cand
        break
sys.path.insert(0, str(PACKAGE / "mcp_server"))
try:
    import proton_paths  # noqa: E402
except Exception as exc:  # pragma: no cover - message d'installation
    print(f"ERREUR : mcp_server/proton_paths.py introuvable dans {PACKAGE} ({exc})", file=sys.stderr)
    raise SystemExit(1)


class InstallError(RuntimeError):
    pass


# --------------------------------------------------------------------------- UI
def step(title: str) -> None:
    print(f"\n== {title}")


def info(message: str) -> None:
    print(f"  {message}")


def warn(message: str) -> None:
    print(f"  ! {message}")


def fail(message: str) -> None:
    raise InstallError(message)


# ------------------------------------------------------------------- filesystem
def _copy_tree(src: Path, dst: Path) -> None:
    """Copie un arbre en ignorant les caches Python et les fichiers temporaires."""
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.tmp", "*.lock")
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ignore)


def _find_register(name: str) -> Path:
    for cand in (PACKAGE / name, PACKAGE / "installer" / name):
        if cand.is_file():
            return cand
    fail(f"{name} introuvable dans {PACKAGE}")


# ----------------------------------------------------------------------- Steam
def steam_libraries() -> List[Path]:
    roots: List[Path] = []
    env_client = os.environ.get("STEAM_COMPAT_CLIENT_INSTALL_PATH")
    if env_client:
        roots.append(Path(env_client))
    roots.extend(Path(p) for p in proton_paths.steam_roots())
    libs: List[Path] = []
    seen = set()
    for root in roots:
        for lib in proton_paths.library_paths(str(root)):
            key = os.path.realpath(lib)
            if key not in seen:
                seen.add(key)
                libs.append(Path(lib))
    return libs


def find_game(game_dir: Optional[str], libs: List[Path]) -> Path:
    if game_dir:
        game = Path(game_dir).expanduser().resolve()
        if not (game / "VRoidStudio.exe").is_file():
            fail(f"VRoidStudio.exe introuvable dans {game}")
        return game
    for lib in libs:
        for name in GAME_DIR_NAMES:
            game = lib / "steamapps" / "common" / name
            if (game / "VRoidStudio.exe").is_file():
                return game.resolve()
    fail("VRoid Studio introuvable. Installez-le depuis Steam, ou passez --game-dir "
         "\"/chemin/steamapps/common/VRoid Studio\".")


def find_prefix(explicit: Optional[str], libs: List[Path]) -> Optional[Path]:
    if explicit:
        raw = explicit
        if raw.lower() in ("off", "none", "false", "0", "no"):
            return None
        p = Path(raw).expanduser()
        if p.name == APP_ID and (p / "pfx").is_dir():
            p = p / "pfx"
        p = p.resolve()
        if not (p / "drive_c").is_dir():
            fail(f"préfixe Proton invalide (drive_c absent) : {p}")
        return p
    env_prefix = os.environ.get("VROID_PROTON_PREFIX")
    if env_prefix and env_prefix.lower() not in ("off", "none", "false", "0", "no", "auto"):
        p = Path(env_prefix).expanduser()
        if p.name == APP_ID and (p / "pfx").is_dir():
            p = p / "pfx"
        if (p / "drive_c").is_dir():
            return p.resolve()
    found = proton_paths.discover_prefix(APP_ID, roots=[str(x) for x in libs])
    if found:
        return Path(found)
    compat = os.environ.get("STEAM_COMPAT_DATA_PATH")
    if compat:
        p = Path(compat).expanduser()
        if p.name == APP_ID and (p / "pfx").is_dir():
            p = p / "pfx"
        if (p / "drive_c").is_dir():
            return p.resolve()
    return None


def game_running() -> bool:
    """Vrai si un processus dont l'exécutable est VRoidStudio.exe tourne.

    On inspecte argv[0] de /proc : chercher la chaîne dans toute la ligne de
    commande ferait un faux positif avec la commande d'installation elle-même.
    """
    proc = Path("/proc")
    if not proc.is_dir():
        return False
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        argv0 = raw.split(b"\0", 1)[0].decode("utf-8", "replace").replace("\\", "/")
        if os.path.basename(argv0).lower() == "vroidstudio.exe":
            return True
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip().lower()
        except OSError:
            continue
        if comm == "vroidstudio.exe":
            return True
    return False


def check_writable(path: Path) -> None:
    if not os.access(path, os.W_OK):
        fail(f"{path} n'est pas accessible en écriture. Steam appartient peut-être à un autre "
             f"utilisateur ; relancez avec sudo si c'est voulu, ou installez VRoid dans une "
             f"bibliothèque Steam personnelle.")


# --------------------------------------------------------------------- BepInEx
def bepinex_state(game: Path) -> str:
    core = game / "BepInEx" / "core"
    if ((core / "BepInEx.Unity.IL2CPP.dll").is_file()
            and (core / "BepInEx.Core.dll").is_file()):
        return "ok"
    if (game / "BepInEx").exists() or (game / "winhttp.dll").exists():
        return "other"
    return "none"


def backup_bepinex(game: Path) -> Optional[Path]:
    present = [game / name for name in BIE_FILES if (game / name).exists()]
    if not present:
        return None
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = game / f"BepInEx_sauvegarde_{stamp}"
    dest.mkdir(parents=True, exist_ok=False)
    for src in present:
        shutil.move(str(src), str(dest / src.name))
    return dest


def _safe_extract(archive: Path, dest: Path) -> None:
    dest = dest.resolve()
    with zipfile.ZipFile(archive) as zf:
        for member in zf.infolist():
            name = member.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if not parts or any(p == ".." for p in parts) or name.startswith("/"):
                fail(f"archive BepInEx dangereuse : {member.filename!r}")
            target = (dest / Path(*parts)).resolve()
            if dest not in target.parents and target != dest:
                fail(f"archive BepInEx dangereuse : {member.filename!r}")
        zf.extractall(dest)


def download_bepinex(dest: Path) -> Path:
    info(f"Téléchargement de BepInEx {BIE_VERSION}...")
    tmp = dest / "bepinex.zip"
    req = urllib.request.Request(BIE_URL, headers={"User-Agent": "VRoidMcp-Linux/0.15"})
    try:
        with urllib.request.urlopen(req, timeout=120) as response, open(tmp, "wb") as fh:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if total:
                    print(f"\r  {done * 100 // total:3d}%  {done // (1 << 20)} Mio", end="")
        print()
    except Exception as exc:
        fail(f"téléchargement de BepInEx impossible : {exc}")
    digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
    if digest != BIE_SHA256:
        fail(f"empreinte BepInEx invalide : {digest} (attendu {BIE_SHA256})")
    info("Archive BepInEx vérifiée (SHA-256).")
    return tmp


def install_bepinex(game: Path, archive: Optional[str], force: bool, skip: bool) -> Tuple[bool, Optional[Path]]:
    """Retourne (installé par nous, dossier de sauvegarde)."""
    state = bepinex_state(game)
    if skip:
        info("Étape BepInEx ignorée (--skip-bepinex).")
        return False, None
    if state == "ok" and not force:
        info(f"BepInEx {BIE_VERSION} déjà en place : conservé (--force-bepinex pour remplacer).")
        return False, None

    with tempfile.TemporaryDirectory(prefix="vroidmcp-bepinex-") as tmp:
        tmp_dir = Path(tmp)
        if archive:
            zip_path = Path(archive).expanduser().resolve()
            if not zip_path.is_file():
                fail(f"archive BepInEx introuvable : {zip_path}")
            digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
            if digest != BIE_SHA256:
                fail(f"empreinte de {zip_path} invalide : {digest}")
        else:
            zip_path = download_bepinex(tmp_dir)
        extract = tmp_dir / "x"
        extract.mkdir()
        _safe_extract(zip_path, extract)
        if not (extract / "winhttp.dll").is_file():
            fail("archive BepInEx inattendue : winhttp.dll absent")

        # Téléchargement et extraction réussis : on ne touche à l'installation
        # existante qu'à partir d'ici.
        backup = None
        if state != "none":
            if state == "ok":
                info("Réinstallation forcée de BepInEx.")
            else:
                info("Autre BepInEx détecté : sauvegarde puis remplacement.")
            backup = backup_bepinex(game)
            if backup:
                info(f"Sauvegarde : {backup}")
            else:
                info("Aucun fichier BepInEx à sauvegarder.")
        for item in extract.iterdir():
            target = game / item.name
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            else:
                shutil.copy2(item, target)
    info(f"BepInEx {BIE_VERSION} installé dans {game}.")
    return True, backup


# ----------------------------------------------------------------------- plugin
def plugin_candidates() -> Iterable[Path]:
    yield PACKAGE / "plugin" / "VRoidMcpBridge.dll"
    for cfg in ("Release", "Debug"):
        yield PACKAGE / "VRoidMcpBridge" / "bin" / cfg / "net6.0" / "VRoidMcpBridge.dll"


def find_plugin(explicit: Optional[str]) -> Optional[Path]:
    if explicit:
        path = Path(explicit).expanduser().resolve()
        if path.is_dir():
            path = path / "VRoidMcpBridge.dll"
        if not path.is_file():
            fail(f"plugin introuvable : {path}")
        return path
    for cand in plugin_candidates():
        if cand.is_file():
            return cand.resolve()
    return None


def build_plugin(game: Path) -> Path:
    dotnet = shutil.which("dotnet")
    if not dotnet:
        fail("dotnet introuvable. Installez le SDK .NET 6+ (paquet dotnet-sdk) ou passez --plugin.")
    csproj = PACKAGE / "VRoidMcpBridge" / "VRoidMcpBridge.csproj"
    if not csproj.is_file():
        fail(f"{csproj} introuvable ; impossible de compiler le plugin.")
    out = PACKAGE / "VRoidMcpBridge" / "bin" / "Release" / "net6.0"
    info(f"Compilation du plugin avec {dotnet} (GameDir={game})...")
    cmd = [dotnet, "build", str(csproj), "-c", "Release", "-p:SkipCopy=true",
           f"-p:GameDir={game}", "-o", str(out)]
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as exc:
        fail(f"compilation du plugin échouée ({exc.returncode}). BepInEx doit avoir généré "
             f"BepInEx/interop : lancez VRoid une première fois avec BepInEx, puis relancez.")
    dll = out / "VRoidMcpBridge.dll"
    if not dll.is_file():
        fail(f"compilation terminée mais {dll} est absent.")
    return dll


def install_plugin(game: Path, dll: Path) -> Path:
    plugin_dir = game / "BepInEx" / "plugins" / "VRoidMcpBridge"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    target = plugin_dir / "VRoidMcpBridge.dll"
    try:
        same = target.exists() and os.path.samefile(dll, target)
    except OSError:
        same = False
    if same:
        info(f"Plugin déjà en place : {target}")
    else:
        shutil.copy2(dll, target)
        info(f"Plugin installé : {target}")
    return plugin_dir


# ----------------------------------------------------------------------- server
SERVER_TREES = ("mcp_server", "tools", "docs", "config")
SERVER_FILES = ("README.md", "README-fr.md", "README-ja.md", "README-zh.md",
                "LICENSE", "THIRD_PARTY_NOTICES.md")


def copy_server(mcp_dir: Path) -> Path:
    mcp_dir.mkdir(parents=True, exist_ok=True)
    for name in SERVER_TREES:
        src = PACKAGE / name
        if src.is_dir():
            _copy_tree(src, mcp_dir / name)
    for name in SERVER_FILES:
        src = PACKAGE / name
        if src.is_file():
            shutil.copy2(src, mcp_dir / name)
    cache = mcp_dir / "preset_cache"
    if not cache.is_dir():
        cache.mkdir(parents=True)
        info(f"Cache des presets vide créé : {cache}")
    else:
        info(f"Cache des presets existant conservé : {cache}")
    server = mcp_dir / "mcp_server" / "vroid_mcp.py"
    if not server.is_file():
        fail(f"serveur MCP absent après copie : {server}")
    return server


# ----------------------------------------------------------------------- Python
def _python_ok(exe: str) -> bool:
    try:
        result = subprocess.run(
            [exe, "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)"],
            capture_output=True, timeout=15)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _python_has_libs(exe: str) -> bool:
    try:
        result = subprocess.run([exe, "-c", "import numpy, PIL"], capture_output=True, timeout=30)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def select_python(explicit: Optional[str], mcp_dir: Path, no_venv: bool) -> str:
    candidates: List[str] = []
    if explicit:
        candidates.append(shutil.which(explicit) or explicit)
    else:
        for name in ("python3", "python"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
        candidates.append(sys.executable)
    candidates = list(dict.fromkeys(c for c in candidates if c))

    first: Optional[str] = None
    for exe in candidates:
        if not _python_ok(exe):
            continue
        if first is None:
            first = exe
        if _python_has_libs(exe):
            info(f"Python : {exe} (numpy et Pillow disponibles).")
            return exe
    if not first:
        fail("Python 3.9+ introuvable. Installez python3, puis relancez.")

    if no_venv:
        warn(f"Python : {first} — numpy/Pillow absents ; vignettes et textures limitées.")
        return first

    venv = mcp_dir / "venv"
    venv_py = venv / "bin" / "python"
    if venv_py.is_file() and _python_has_libs(str(venv_py)):
        info(f"Python du venv : {venv_py} (numpy et Pillow disponibles).")
        return str(venv_py)
    info(f"numpy/Pillow absents de {first} : création d'un venv dans {venv}...")
    try:
        subprocess.run([first, "-m", "venv", str(venv)], check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        warn(f"création du venv impossible ({exc}) ; utilisation de {first}.")
        return first
    if _python_has_libs(str(venv_py)):
        return str(venv_py)
    try:
        subprocess.run([str(venv_py), "-m", "pip", "install", "--disable-pip-version-check",
                        "numpy", "pillow"], check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        warn(f"installation de numpy/Pillow impossible ({exc}).")
        warn("Le serveur fonctionnera, mais les vignettes et retouches de textures seront limitées.")
        return first
    if _python_has_libs(str(venv_py)):
        info(f"Python du venv : {venv_py} (numpy et Pillow installés).")
        return str(venv_py)
    warn("numpy/Pillow toujours absents après installation ; utilisation du Python système.")
    return first


# ------------------------------------------------------------------ registration
def _env_args(prefix: Optional[Path], mcp_dir: Path) -> List[str]:
    env = {
        "VROID_PRESET_CACHE": str(mcp_dir / "preset_cache"),
    }
    if prefix:
        env["VROID_PROTON_PREFIX"] = str(prefix)
    for name in ("VROID_WINE_DRIVES", "VROID_WINE_Z_DRIVE", "VROID_PROTON_APPID"):
        value = os.environ.get(name)
        if value:
            env[name] = value
    return [f"--env={key}={value}" for key, value in env.items()]


def register_claude(python: str, server: Path, env_args: List[str], remove: bool) -> None:
    reg = _find_register("register_mcp.py")
    targets: List[Path] = []
    home = Path.home()
    claude_json = home / ".claude.json"
    if claude_json.is_file() or (home / ".claude").is_dir() or shutil.which("claude"):
        targets.append(claude_json)
    for candidate in (home / ".config" / "Claude" / "claude_desktop_config.json",
                      home / ".config" / "claude-desktop" / "claude_desktop_config.json"):
        if candidate.parent.is_dir():
            targets.append(candidate)
    if not targets:
        info("Claude Code / Claude Desktop non détecté : déclaration ignorée.")
        return
    for target in targets:
        cmd = [python, "-X", "utf8", str(reg), str(target)]
        if remove:
            cmd.append("--remove")
        else:
            cmd += [str(python), str(server)] + env_args
        try:
            subprocess.run(cmd, check=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            warn(f"échec de la mise à jour de {target} ({exc}).")

    if not remove:
        info("Claude Code / Desktop : redémarrez l'application pour charger les outils vroid_*.")


def register_dsh(python: str, server: Path, env_args: List[str], remove: bool) -> None:
    reg = _find_register("register_dsh.py")
    cmd = [python, "-X", "utf8", str(reg), str(python), str(server)]
    if remove:
        cmd.append("--remove")
    else:
        cmd += env_args
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as exc:
        warn(f"DeepSeek Harness : {exc}")
        return
    output = (result.stdout or "").strip()
    if output:
        for line in output.splitlines():
            info(line)
    if result.returncode == 2:
        info("DeepSeek Harness non détecté : connecteur ignoré.")
    elif result.returncode != 0:
        warn("échec de la déclaration dans DeepSeek Harness.")
    elif not remove:
        info("DeepSeek Harness : redémarrez-le pour charger les outils vroid_*.")


def _skill_source() -> Optional[Path]:
    for cand in (PACKAGE / "agent" / "skills" / "vroid-studio",
                 PACKAGE / "skills" / "vroid-studio"):
        if (cand / "SKILL.md").is_file():
            return cand
    return None


def install_skills(remove: bool, claude: bool = True, dsh: bool = True) -> None:
    home = Path.home()
    src = _skill_source()
    roots: List[Path] = []
    if claude and (home / ".claude").is_dir():
        roots.append(home / ".claude" / "skills")
    dsh_home = Path(os.environ.get("DSH_HOME") or (home / ".dsh"))
    if dsh and (dsh_home / "profiles").is_dir():
        roots.append(dsh_home / "skills")
    if not roots:
        return
    if not remove and not src:
        warn("skill vroid-studio absent du paquet : installation ignorée.")
        return
    for root in roots:
        dst = root / "vroid-studio"
        if remove:
            marker = dst / "SKILL.md"
            try:
                if marker.is_file() and re.search(r"(?m)^name:\s*vroid-studio\s*$",
                                                  marker.read_text(encoding="utf-8")):
                    shutil.rmtree(dst)
                    info(f"Skill retiré : {dst}")
            except OSError as exc:
                warn(f"retrait du skill {dst} impossible : {exc}")
            continue
        try:
            _copy_tree(src, dst)  # type: ignore[arg-type]
            info(f"Skill vroid-studio installé : {dst}")
        except OSError as exc:
            warn(f"installation du skill {dst} impossible : {exc}")


# ------------------------------------------------------------ Steam launch options
def _find_named_block(text: str, key: str, start: int = 0) -> Optional[Tuple[int, int]]:
    """Trouve le bloc ``"key" { ... }`` et renvoie (index de {, index de })."""
    match = re.search(r'"' + re.escape(key) + r'"\s*\{', text[start:])
    if not match:
        return None
    open_index = start + match.end() - 1
    depth = 0
    in_string = False
    escaped = False
    for i in range(open_index, len(text)):
        char = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        else:
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return open_index, i
    return None


def _escape_vdf(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _launch_value(existing: str) -> str:
    if "WINEDLLOVERRIDES" in existing and "winhttp" in existing:
        return existing
    existing = existing.strip()
    if not existing:
        return LAUNCH_VALUE
    # Si l'utilisateur a déjà un WINEDLLOVERRIDES (dinput8, etc.), on l'enrichit
    # au lieu d'ajouter une seconde affectation qui écraserait la première.
    match = re.search(r'WINEDLLOVERRIDES\s*=\s*"([^"]*)"', existing)
    if match:
        value = match.group(1).strip().rstrip(",")
        value = (value + ",winhttp=n,b").lstrip(",")
        return existing[:match.start(1)] + value + existing[match.end(1):]
    # L'affectation d'environnement doit être en tête pour que Steam la reconnaisse.
    return LAUNCH_ENV + " " + existing


def update_launch_options(text: str, app_id: str = APP_ID) -> Optional[str]:
    """Ajoute l'option BepInEx dans un localconfig.vdf. None si l'app est absente."""
    root = _find_named_block(text, "UserLocalConfigStore")
    if not root:
        return None
    software = _find_named_block(text, "Software", root[0] + 1)
    if not software:
        return None
    valve = _find_named_block(text, "Valve", software[0] + 1)
    if not valve:
        return None
    steam = _find_named_block(text, "Steam", valve[0] + 1)
    if not steam:
        return None
    apps = _find_named_block(text, "apps", steam[0] + 1)
    if not apps:
        return None
    app = _find_named_block(text, str(app_id), apps[0] + 1)
    if not app:
        return None
    body = text[app[0] + 1:app[1]]
    match = re.search(r'("LaunchOptions"\s*")((?:[^"\\]|\\.)*)(")', body)
    if match:
        old = match.group(2).replace("\\\\", "\\").replace('\\"', '"')
        new = _launch_value(old)
        return text[:app[0] + 1] + body[:match.start(2)] + _escape_vdf(new) + body[match.end(2):] + text[app[1]:]
    # Pas de clé : insérer avant l'accolade fermante du bloc app.
    close = app[1]
    line_start = text.rfind("\n", 0, close) + 1
    indent_match = re.match(r"[ \t]*", text[line_start:])
    indent = indent_match.group(0) if indent_match else "\t\t\t"
    insert = f'{indent}\t"LaunchOptions"\t\t"{_escape_vdf(LAUNCH_VALUE)}"\n'
    return text[:line_start] + insert + text[line_start:]


def _strip_winhttp(value: str) -> str:
    """Retire winhttp=n,b d'une valeur de lancement, en préservant les autres overrides."""
    match = re.search(r'WINEDLLOVERRIDES\s*=\s*"([^"]*)"', value)
    if match:
        # Les virgules séparent aussi les drapeaux d'un même override
        # (winhttp=n,b) : on ne coupe qu'avant un nouveau "dll=...".
        parts = [p.strip() for p in re.split(r",(?=[^,]*=)", match.group(1)) if p.strip()]
        parts = [p for p in parts if not p.lower().startswith("winhttp=")]
        if parts:
            return (value[:match.start(1)] + ",".join(parts) + value[match.end(1):]).strip()
        before = value[:match.start(0)].rstrip()
        after = value[match.end(0):].lstrip()
        return (before + (" " if before and after else "") + after).strip()
    return re.sub(r'^WINEDLLOVERRIDES="winhttp=n,b"\s*', "", value).strip()


def remove_launch_options(text: str, app_id: str = APP_ID) -> Optional[str]:
    root = _find_named_block(text, "UserLocalConfigStore")
    if not root:
        return None
    software = _find_named_block(text, "Software", root[0] + 1)
    if not software:
        return None
    valve = _find_named_block(text, "Valve", software[0] + 1)
    steam = _find_named_block(text, "Steam", valve[0] + 1) if valve else None
    apps = _find_named_block(text, "apps", steam[0] + 1) if steam else None
    app = _find_named_block(text, str(app_id), apps[0] + 1) if apps else None
    if not app:
        return None
    body = text[app[0] + 1:app[1]]
    match = re.search(r'("LaunchOptions"\s*")((?:[^"\\]|\\.)*)(")', body)
    if not match:
        return text
    old = match.group(2).replace("\\\\", "\\").replace('\\"', '"')
    new = _strip_winhttp(old)
    if new == "%command%" and "winhttp" in old.lower():
        new = ""
    return text[:app[0] + 1] + body[:match.start(2)] + _escape_vdf(new) + body[match.end(2):] + text[app[1]:]


def localconfig_files() -> List[Path]:
    files: List[Path] = []
    seen = set()
    for root in proton_paths.steam_roots():
        userdata = Path(root).expanduser() / "userdata"
        if not userdata.is_dir():
            continue
        for account in userdata.iterdir():
            path = account / "config" / "localconfig.vdf"
            if path.is_file():
                key = os.path.realpath(path)
                if key not in seen:
                    seen.add(key)
                    files.append(path)
    return files


def write_vdf(path: Path, text: str) -> None:
    backup = path.with_name(path.name + ".bak-vroidmcp")
    if not backup.exists():
        shutil.copy2(path, backup)
    tmp = path.with_name(path.name + ".tmp-vroidmcp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def set_launch_options(remove: bool, force: bool) -> None:
    if game_running() and not force:
        fail("VRoid Studio est ouvert : fermez-le avant de modifier les options de lancement.")
    if subprocess.run(["pgrep", "-x", "steam"], capture_output=True).returncode == 0 and not force:
        fail("Steam est ouvert : quittez Steam (il réécrit localconfig.vdf), ou utilisez --force.")
    files = localconfig_files()
    if not files:
        warn("localconfig.vdf introuvable : lancez VRoid une fois via Steam, puis ajoutez "
             f"manuellement l'option : {LAUNCH_VALUE}")
        return
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            warn(f"lecture de {path} impossible : {exc}")
            continue
        updated = (remove_launch_options(text) if remove else update_launch_options(text))
        if updated is None:
            warn(f"{path} : VRoid Studio (app {APP_ID}) absent ; option non modifiée.")
            continue
        if updated == text:
            info(f"{path} : option déjà {'absente' if remove else 'en place'}.")
            continue
        try:
            write_vdf(path, updated)
            info(f"{path} : option de lancement {'retirée' if remove else 'ajoutée'}.")
        except OSError as exc:
            warn(f"écriture de {path} impossible : {exc}")


# ----------------------------------------------------------------------- install
def install(args: argparse.Namespace) -> int:
    step("VRoid Studio")
    libs = steam_libraries()
    game = find_game(args.game_dir, libs)
    info(f"Jeu : {game}")
    prefix = find_prefix(args.prefix, libs)
    if prefix:
        info(f"Préfixe Proton : {prefix}")
    else:
        warn("Préfixe Proton introuvable : lancez VRoid une fois via Steam/Proton, puis relancez "
             "l'installation pour activer la traduction des chemins.")
    if game_running():
        fail("VRoid Studio est ouvert. Enregistrez votre travail, fermez-le, puis relancez.")
    check_writable(game)

    plugin = find_plugin(args.plugin)
    if not plugin and not args.build_plugin:
        fail("Plugin VRoidMcpBridge.dll introuvable dans ce paquet. Utilisez la release Linux "
             "(dossier plugin/), passez --plugin, ou --build-plugin après un premier lancement.")
    if plugin:
        info(f"Plugin source : {plugin}")

    step("BepInEx")
    installed, backup = install_bepinex(game, args.bepinex_zip, args.force_bepinex, args.skip_bepinex)
    if not plugin:
        plugin = build_plugin(game)
    plugin_dir = install_plugin(game, plugin)

    step("Serveur MCP")
    mcp_dir = Path(args.mcp_dir).expanduser().resolve() if args.mcp_dir else _default_mcp_dir()
    server = copy_server(mcp_dir)
    info(f"Serveur : {server}")

    step("Python")
    python = select_python(args.python, mcp_dir, args.no_venv)

    state = {
        "version": 1,
        "platform": "linux",
        "appId": APP_ID,
        "gameDir": str(game),
        "protonPrefix": str(prefix) if prefix else None,
        "mcpDir": str(mcp_dir),
        "pluginDir": str(plugin_dir),
        "bepInExOwned": bool(installed),
        "bepInExBackup": str(backup) if backup else None,
        "python": python,
        "installedAt": _dt.datetime.now().isoformat(timespec="seconds"),
    }
    try:
        (mcp_dir / "install-state.json").write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        info(f"État d'installation : {mcp_dir / 'install-state.json'}")
    except OSError as exc:
        warn(f"écriture de l'état impossible : {exc}")

    step("Assistants")
    env_args = _env_args(prefix, mcp_dir)
    if args.no_claude:
        info("Claude ignoré (--no-claude).")
    else:
        register_claude(python, server, env_args, remove=False)
    if args.no_dsh:
        info("DeepSeek Harness ignoré (--no-dsh).")
    else:
        register_dsh(python, server, env_args, remove=False)
    if args.no_skill:
        info("Skill vroid-studio ignoré (--no-skill).")
    else:
        install_skills(remove=False, claude=not args.no_claude, dsh=not args.no_dsh)

    step("Options de lancement Steam")
    print(f"  Ajoutez ceci dans Steam > VRoid Studio > Propriétés > Options de lancement :")
    print(f"    {LAUNCH_VALUE}")
    print("  (ou relancez avec --set-launch-options, Steam fermé, pour l'écrire automatiquement)")
    if args.set_launch_options:
        set_launch_options(remove=False, force=args.force)

    step("Terminé")
    info("Lancez VRoid Studio via Steam. Le premier démarrage après BepInEx peut prendre")
    info("plusieurs minutes (génération des assemblages d'interopérabilité).")
    info("Vérification : http://127.0.0.1:7811/status doit répondre, puis vroid_status.")
    info("Redémarrez Claude Code / Claude Desktop / DeepSeek Harness pour charger les outils.")
    return 0


def _default_mcp_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return (base / "VRoidMcp").resolve()


def uninstall(args: argparse.Namespace) -> int:
    step("Désinstallation")
    initial_dir = Path(args.mcp_dir).expanduser() if args.mcp_dir else _default_mcp_dir()
    state_path = initial_dir / "install-state.json"
    state = {}
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            warn(f"état d'installation illisible : {state_path}")

    game = Path(state.get("gameDir")).expanduser() if state.get("gameDir") else None
    if not game:
        try:
            game = find_game(args.game_dir, steam_libraries())
        except InstallError:
            game = None
    mcp_dir = Path(state.get("mcpDir") or args.mcp_dir).expanduser() if (state.get("mcpDir") or args.mcp_dir) else _default_mcp_dir()
    python = str(state.get("python") or sys.executable)

    if game and (game / "BepInEx" / "plugins" / "VRoidMcpBridge").exists():
        try:
            shutil.rmtree(game / "BepInEx" / "plugins" / "VRoidMcpBridge")
            info(f"Plugin retiré : {game / 'BepInEx' / 'plugins' / 'VRoidMcpBridge'}")
        except OSError as exc:
            warn(f"retrait du plugin impossible : {exc}")

    try:
        register_claude(python, mcp_dir / "mcp_server" / "vroid_mcp.py", [], remove=True)
    except InstallError as exc:
        warn(str(exc))
    try:
        register_dsh(python, mcp_dir / "mcp_server" / "vroid_mcp.py", [], remove=True)
    except InstallError as exc:
        warn(str(exc))
    install_skills(remove=True, claude=not args.no_claude, dsh=not args.no_dsh)

    remove_bepinex = args.remove_bepinex or args.full_cleanup
    if remove_bepinex and game:
        if state.get("bepInExOwned") or args.remove_bepinex:
            for name in BIE_FILES:
                target = game / name
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                elif target.exists():
                    try:
                        target.unlink()
                    except OSError:
                        pass
            info("BepInEx retiré (les sauvegardes BepInEx_sauvegarde_* sont conservées).")
        else:
            info("BepInEx n'a pas été installé par ce script : conservé.")

    if args.remove_launch_options:
        set_launch_options(remove=True, force=args.force)

    if args.remove_data or args.full_cleanup:
        try:
            shutil.rmtree(mcp_dir)
            info(f"Serveur et cache retirés : {mcp_dir}")
        except OSError as exc:
            warn(f"retrait de {mcp_dir} impossible : {exc}")
    else:
        info(f"Serveur et cache conservés : {mcp_dir}")
    info("Désinstallation terminée.")
    return 0


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Installe VRoid MCP Bridge sous Linux avec Steam Proton.")
    ap.add_argument("--game-dir", help="dossier de VRoid Studio (défaut : bibliothèques Steam)")
    ap.add_argument("--prefix", help="préfixe Proton (.../compatdata/1486350/pfx)")
    ap.add_argument("--mcp-dir", help="dossier du serveur (défaut : ~/.local/share/VRoidMcp)")
    ap.add_argument("--plugin", help="chemin de VRoidMcpBridge.dll")
    ap.add_argument("--build-plugin", action="store_true",
                    help="compiler le plugin avec dotnet si la DLL n'est pas fournie")
    ap.add_argument("--bepinex-zip", help="archive BepInEx locale (sinon téléchargée)")
    ap.add_argument("--skip-bepinex", action="store_true")
    ap.add_argument("--force-bepinex", action="store_true")
    ap.add_argument("--python", help="interpréteur Python à utiliser")
    ap.add_argument("--no-venv", action="store_true", help="ne pas créer de venv pour numpy/Pillow")
    ap.add_argument("--no-claude", action="store_true")
    ap.add_argument("--no-dsh", action="store_true")
    ap.add_argument("--no-skill", action="store_true")
    ap.add_argument("--set-launch-options", action="store_true",
                    help="écrire WINEDLLOVERRIDES dans localconfig.vdf (Steam fermé)")
    ap.add_argument("--force", action="store_true", help="forcer malgré Steam/VRoid ouvert")
    ap.add_argument("--remove-launch-options", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--remove-bepinex", action="store_true")
    ap.add_argument("--remove-data", action="store_true")
    ap.add_argument("--full-cleanup", action="store_true",
                    help="équivaut à --remove-bepinex --remove-data --remove-launch-options")
    return ap.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if args.full_cleanup:
        args.remove_bepinex = True
        args.remove_data = True
        args.remove_launch_options = True
    try:
        if args.uninstall:
            return uninstall(args)
        return install(args)
    except InstallError as exc:
        print(f"\nERREUR : {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrompu.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
