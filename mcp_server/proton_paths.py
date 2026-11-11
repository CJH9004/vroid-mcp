"""Traduction des chemins entre l'hôte Linux et un préfixe Steam Proton/Wine.

VRoid Studio tourne dans un préfixe Proton : le plugin BepInEx est un processus
Windows et ne comprend que les chemins Windows. Le serveur MCP, lui, tourne
nativement sous Linux. Sans traduction :

- ``/home/moi/modele.vroid`` est vu par le plugin comme ``C:\\home\\moi\\modele.vroid``
  (lecture/écriture dans le préfixe, pas dans le home) ;
- les objets personnalisés renvoyés par VRoid (``C:\\users\\steamuser\\...``) sont
  invisibles du serveur MCP.

Ce module fait la conversion dans les deux sens :

    /home/moi/modele.vroid                 <-> Z:\\home\\moi\\modele.vroid
    <prefix>/drive_c/users/steamuser/...   <-> C:\\users\\steamuser\\...

La configuration est lue dans l'environnement, avec auto-détection du préfixe
Steam de VRoid Studio (app 1486350 par défaut) :

- ``VROID_PROTON_PREFIX`` : chemin du préfixe (``.../compatdata/1486350/pfx``),
  ou ``off`` / ``none`` pour désactiver la traduction ;
- ``VROID_PROTON_APPID`` : identifiant Steam (défaut 1486350) ;
- ``VROID_WINE_DRIVES`` : lecteurs supplémentaires, ``D=/mnt/data,E=/mnt/games`` ;
- ``VROID_WINE_Z_DRIVE`` : lettre du lecteur racine Wine (défaut ``Z``) ;
- ``VROID_STEAM_ROOT`` : racine Steam à utiliser pour l'auto-détection.

Sur Windows, ou si aucun préfixe n'est trouvé, toutes les fonctions sont des
identités : le comportement existant est inchangé.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

DEFAULT_APP_ID = "1486350"
ENV_PREFIX = "VROID_PROTON_PREFIX"
ENV_APP_ID = "VROID_PROTON_APPID"
ENV_DRIVES = "VROID_WINE_DRIVES"
ENV_Z_DRIVE = "VROID_WINE_Z_DRIVE"
ENV_STEAM_ROOT = "VROID_STEAM_ROOT"

# Champs JSON qui contiennent un chemin de fichier. Les autres champs "path"
# (par exemple "Face/Eyes/...") sont des chemins logiques et restent intacts :
# la conversion ne touche qu'aux chaînes absolues.
PATH_KEYS = frozenset({"path", "file", "currentFile"})

_WIN_ABS = re.compile(r"^(?:\\\\\?\\)?([A-Za-z]):(?:[\\/](.*))?$")
_DRIVE = re.compile(r"^[A-Za-z]$")

# Racines Steam usuelles sur Linux (paquet natif, Flatpak, Snap).
STEAM_ROOTS = (
    "~/.steam/steam",
    "~/.steam/root",
    "~/.local/share/Steam",
    "~/.var/app/com.valvesoftware.Steam/.local/share/Steam",
    "~/snap/steam/common/.local/share/Steam",
)


def _norm(value: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(value)))


def _real(value: str) -> str:
    try:
        return os.path.realpath(value)
    except OSError:
        return _norm(value)


def _unescape_vdf(value: str) -> str:
    """Décode les échappements d'une valeur KeyValues Valve."""
    return value.replace("\\\\", "\\").replace('\\"', '"')


def library_paths(root: str) -> List[str]:
    """Bibliothèques Steam d'une racine : la racine elle-même + libraryfolders.vdf."""
    root = _norm(root)
    found: List[str] = []
    if os.path.isdir(os.path.join(root, "steamapps")):
        found.append(root)
    vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
    try:
        with open(vdf, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        text = ""
    for match in re.finditer(r'"path"\s*"((?:[^"\\]|\\.)*)"', text):
        found.append(_norm(_unescape_vdf(match.group(1))))
    # Certaines installations n'ont pas de libraryfolders.vdf (ou un format
    # inattendu) : le dossier compatdata de la racine reste une piste utile.
    return _uniq(found)


def _uniq(values: Iterable[str]) -> List[str]:
    out: List[str] = []
    seen = set()
    for value in values:
        key = _real(value)
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out


def steam_roots() -> List[str]:
    """Racines Steam candidates, dans l'ordre de préférence."""
    roots: List[str] = []
    for env in (ENV_STEAM_ROOT, "STEAM_ROOT"):
        value = os.environ.get(env)
        if value:
            roots.append(value)
    roots.extend(STEAM_ROOTS)
    return _uniq(roots)


def discover_prefix(app_id: str = DEFAULT_APP_ID, roots: Optional[Iterable[str]] = None) -> Optional[str]:
    """Trouve ``.../steamapps/compatdata/<appid>/pfx`` dans les bibliothèques Steam."""
    app_id = str(app_id).strip()
    if not app_id:
        return None
    for root in roots if roots is not None else steam_roots():
        for lib in library_paths(root):
            pfx = os.path.join(lib, "steamapps", "compatdata", app_id, "pfx")
            if os.path.isdir(os.path.join(pfx, "drive_c")):
                return _real(pfx)
    return None


def _normalize_prefix(value: Optional[str], app_id: str) -> Optional[str]:
    """Accepte le préfixe, son dossier compatdata, ou ``auto``."""
    if not value:
        return discover_prefix(app_id)
    text = os.path.expanduser(str(value).strip())
    if text.lower() in ("off", "none", "false", "0", "no"):
        return None
    if text.lower() in ("auto", "detect"):
        return discover_prefix(app_id)
    # On tolère .../compatdata/<appid> au lieu de .../compatdata/<appid>/pfx.
    if os.path.basename(text) == str(app_id) and os.path.isdir(os.path.join(text, "pfx")):
        text = os.path.join(text, "pfx")
    return _real(text)


def parse_drives(value: Optional[str]) -> Dict[str, str]:
    """Parse ``D=/mnt/data,E=/mnt/games`` en {'D': '/mnt/data', ...}."""
    out: Dict[str, str] = {}
    if not value:
        return out
    for item in re.split(r"[,;]", value):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            continue
        drive, path = item.split("=", 1)
        drive = drive.strip().rstrip(":").upper()
        path = path.strip()
        if _DRIVE.match(drive) and drive not in ("C", "Z") and os.path.isabs(path):
            out[drive] = _norm(path)
    return out


class ProtonPaths:
    """Convertisseur bidirectionnel hôte Linux <-> chemins Windows du préfixe."""

    def __init__(self, prefix: Optional[str] = None, app_id: str = DEFAULT_APP_ID,
                 drives: Optional[Dict[str, str]] = None, z_drive: str = "Z",
                 source: str = ""):
        self.app_id = str(app_id)
        self.source = source
        z_drive = (z_drive or "Z").strip().rstrip(":").upper()
        self.z_drive = z_drive if _DRIVE.match(z_drive) and z_drive != "C" else "Z"
        self.drives: Dict[str, str] = {}
        for drive, path in (drives or {}).items():
            drive = str(drive).strip().rstrip(":").upper()
            if _DRIVE.match(drive) and drive not in ("C", self.z_drive) and path:
                self.drives[drive] = _norm(path)
        self.prefix = _real(prefix) if prefix else None
        self.drive_c = os.path.join(self.prefix, "drive_c") if self.prefix else None
        self.enabled = bool(self.prefix and self.drive_c and os.path.isdir(self.drive_c))

    # ------------------------------------------------------------------ config
    @classmethod
    def from_environment(cls) -> "ProtonPaths":
        app_id = os.environ.get(ENV_APP_ID) or DEFAULT_APP_ID
        raw_prefix = os.environ.get(ENV_PREFIX)
        # Sous Windows natif, aucun préfixe Proton : le mode existant reste inchangé.
        if os.name == "nt" and not raw_prefix:
            return cls(prefix=None, app_id=app_id)
        prefix = _normalize_prefix(raw_prefix, app_id)
        return cls(prefix=prefix, app_id=app_id,
                   drives=parse_drives(os.environ.get(ENV_DRIVES)),
                   z_drive=os.environ.get(ENV_Z_DRIVE) or "Z",
                   source="environment" if raw_prefix else "auto")

    def describe(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "prefix": self.prefix,
            "appId": self.app_id,
            "zDrive": self.z_drive + ":",
            "drives": {k + ":": v for k, v in sorted(self.drives.items())},
            "source": self.source,
        }

    # ------------------------------------------------------------- conversions
    def to_windows(self, path: Any) -> Any:
        """Chemin hôte Linux -> chemin Windows (``Z:\\...`` ou ``C:\\...``)."""
        if not self.enabled or not isinstance(path, str) or not path.strip():
            return path
        original = path
        path = os.path.expanduser(path)
        if _WIN_ABS.match(path) or path.startswith("\\\\"):
            return path.replace("/", "\\")
        if not os.path.isabs(path):
            return original
        path = os.path.normpath(path)
        roots: List[Tuple[str, str]] = [("C", self.drive_c)]
        roots.extend((d, r) for d, r in sorted(self.drives.items()))
        for drive, root in roots:
            if path == root:
                return drive + ":\\"
            if path.startswith(root + os.sep):
                rel = os.path.relpath(path, root)
                return drive + ":\\" + rel.replace(os.sep, "\\")
        return self.z_drive + ":\\" + path.lstrip("/").replace("/", "\\")

    def to_host(self, path: Any) -> Any:
        """Chemin Windows -> chemin hôte Linux."""
        if not self.enabled or not isinstance(path, str) or not path.strip():
            return path
        match = _WIN_ABS.match(path.strip())
        if not match:
            return path
        drive = match.group(1).upper()
        rest = match.group(2) or ""
        rest = rest.replace("\\", "/")
        if drive == self.z_drive:
            return "/" + rest if rest else "/"
        if drive == "C" and self.drive_c:
            return os.path.join(self.drive_c, rest) if rest else self.drive_c
        root = self.drives.get(drive)
        if root:
            return os.path.join(root, rest) if rest else root
        # Lecteur inconnu (autre disque Windows non declaré) : on ne devine pas.
        return path

    # --------------------------------------------------------------- JSON walk
    def translate_request(self, obj: Any) -> Any:
        """Traduit les chemins d'une requête vers le plugin (hôte -> Windows)."""
        return _walk(obj, self.to_windows)

    def translate_response(self, obj: Any) -> Any:
        """Traduit les chemins d'une réponse du plugin (Windows -> hôte)."""
        return _walk(obj, self.to_host)


def _walk(obj: Any, fn) -> Any:
    if isinstance(obj, dict):
        out: Dict[Any, Any] = {}
        for key, value in obj.items():
            if key in PATH_KEYS and isinstance(value, str):
                out[key] = fn(value)
            else:
                out[key] = _walk(value, fn)
        return out
    if isinstance(obj, list):
        return [_walk(value, fn) for value in obj]
    if isinstance(obj, tuple):
        return tuple(_walk(value, fn) for value in obj)
    return obj


# --------------------------------------------------------------------- global
_current: Optional[ProtonPaths] = None


def get() -> ProtonPaths:
    global _current
    if _current is None:
        _current = ProtonPaths.from_environment()
    return _current


def configure(prefix: Optional[str] = None, app_id: str = DEFAULT_APP_ID,
              drives: Optional[Dict[str, str]] = None, z_drive: str = "Z") -> ProtonPaths:
    """Remplace la configuration globale (tests, ou appel explicite)."""
    global _current
    _current = ProtonPaths(prefix=prefix, app_id=app_id, drives=drives, z_drive=z_drive,
                           source="configure")
    return _current


def reset() -> None:
    """Oublie la configuration : le prochain appel relit l'environnement."""
    global _current
    _current = None
