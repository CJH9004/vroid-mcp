# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pillow"]
# ///
"""Preuve rendue qu'un masque de peau couvre les UV que le rendu echantillonne vraiment.

On ne juge pas le masque sur le PNG (geometrie) mais sur le rendu : on importe une texture
entierement magenta dans la MainImage de peau et on compte les pixels qui changent par rapport
a une capture BASE. Deux importations, deux mesures :

  S = pixels changes par la texture PLEINE  -> ensemble « peau reellement visible a l'ecran »
  M = pixels changes par la texture « magenta dans le masque seulement »

  couverture  M/S  = |M inter S| / |S|      (doit etre >= 0.99)
  debordement      = |M moins S|            (doit etre 0 : le masque ne repeint rien hors peau)

Chaque importation est suivie d'un /undo, donc le modele est rendu a son etat de depart.
Code de sortie : 0 si les deux criteres passent, 1 sinon, 2 si le pont est injoignable ou s'il n'a pas
la route `/mesh_uv` (version patch/skin-edit), 3 si l'environnement (--mask, modele, groupe) n'est pas pret.

usage :
  python tools/probe_uv_mask.py --mask outputs/vroid/mcp-patch/uv/mask_body_final.png \\
      --out outputs/vroid/mcp-patch/probe
  python tools/probe_uv_mask.py --url http://127.0.0.1:7811 --mask ... --out ... --group BodySkin
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

import numpy as np
from PIL import Image

CAMERA = {"action": "custom", "px": 0, "py": 1.0, "pz": 2.6, "cx": 0, "cy": 1.15, "cz": 0}
DIFF_THRESHOLD = 40          # ecart max par canal RGB entre BASE et capture teintee
EXIT_BRIDGE = 2              # pont injoignable, ou version amont sans /mesh_uv
EXIT_INPUT = 3               # --mask absent, modele/groupe pas pret
BRIDGE_DOWN = "桥未响应，请确认 VRoid 与补丁版插件在运行"


def bridge_down(url, exc):
    """Une ligne lisible au lieu d'une URLError : code 2, pas de traceback."""
    _utf8(sys.stderr)
    print(f"ERREUR: {BRIDGE_DOWN} ({url}: {exc})", file=sys.stderr)
    sys.exit(EXIT_BRIDGE)


def _utf8(stream):
    """Message chinois lisible meme sur une console Windows cp936 : forcer UTF-8."""
    try:
        stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError, OSError):
        pass


def post(url, route, payload=None, timeout=180):
    body = json.dumps(payload or {}).encode()
    req = urllib.request.Request(f"{url}/{route.lstrip('/')}", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, raw
    except (urllib.error.URLError, OSError) as exc:
        bridge_down(url, exc)


def get(url, route, timeout=30):
    try:
        with urllib.request.urlopen(f"{url}/{route.lstrip('/')}", timeout=timeout) as r:
            return json.loads(r.read().decode())
    except (urllib.error.URLError, OSError) as exc:
        bridge_down(url, exc)


def coverage(skin, masked):
    """(ratio M/S, debordement M hors S, |S|, |M|) depuis les deux masques de pixels changes."""
    total = int(np.count_nonzero(skin))
    covered = int(np.count_nonzero(masked & skin))
    return (covered / total if total else 0.0,
            int(np.count_nonzero(masked & ~skin)), total, int(np.count_nonzero(masked)))


def require_patch_bridge(url):
    """Le probe n'a de sens que sur le pont patch/skin-edit : /mesh_uv doit exister."""
    status, body = post(url, "mesh_uv", {})
    if status == 404 or (isinstance(body, dict) and "unknown route" in str(body.get("message"))):
        print(f"ERREUR: {url} ne connait pas /mesh_uv -> il faut le pont patch/skin-edit "
              f"(deploiement de VRoidMcpBridge de la branche patch/skin-edit), pas la version amont.",
              file=sys.stderr)
        sys.exit(EXIT_BRIDGE)
    return status, body


def resolve_skin(url, group):
    """(transferable, image) de la MainImage de peau ; `group` = id complet ou suffixe de type."""
    groups = post(url, "groups", {})[1]
    if not group or group.startswith("TransferableGroupType"):
        wanted = group or "BodySkin"
        matches = [g["id"] for g in groups
                   if g["type"] == wanted or g["type"].endswith("." + wanted)]
    else:
        matches = [group] if group else []
    if len(matches) != 1:
        found = ", ".join(g["type"] for g in groups)
        print(f"ERREUR: groupe {group!r} -> {len(matches)} correspondance(s). Groupes : {found}",
              file=sys.stderr)
        sys.exit(EXIT_INPUT)
    status, layers = post(url, "layers", {"group": matches[0]})
    if not isinstance(layers, list) or not layers or not layers[0].get("images"):
        print(f"ERREUR: /layers {matches[0]} n'a pas d'image de peau : {layers}", file=sys.stderr)
        sys.exit(EXIT_INPUT)
    transferable = layers[0]["transferable"]
    image = layers[0]["images"][0]["image"]
    print(f"groupe {matches[0]}\n  transferable {transferable}\n  image        {image}")
    return transferable, image


def magenta(mask, path):
    img = np.zeros((mask.shape[0], mask.shape[1], 4), np.uint8)
    img[mask] = (255, 0, 255, 255)
    Image.fromarray(img, "RGBA").save(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:7811", help="adresse du pont")
    ap.add_argument("--mask", required=True, help="masque a prouver (PNG, alpha 255 = a repeindre)")
    ap.add_argument("--out", required=True, help="dossier des captures et textures de test")
    ap.add_argument("--group", default=None,
                    help="groupe de peau : id complet ou suffixe de type (defaut BodySkin)")
    ap.add_argument("--width", type=int, default=800)
    ap.add_argument("--height", type=int, default=1000)
    ap.add_argument("--min-ratio", dest="min_ratio", type=float, default=0.99,
                    help="couverture M/S minimale")
    args = ap.parse_args(argv)
    _utf8(sys.stdout)
    _utf8(sys.stderr)

    out = os.path.abspath(args.out)
    if not os.path.isfile(args.mask):
        print(f"ERREUR: {args.mask} introuvable (--mask attend un PNG alpha 255 = a repeindre)",
              file=sys.stderr)
        return EXIT_INPUT
    try:
        mask = np.array(Image.open(args.mask).convert("RGBA"))[..., 3] > 0
    except OSError as exc:
        print(f"ERREUR: {args.mask} illisible : {exc}", file=sys.stderr)
        return EXIT_INPUT
    if not mask.any():
        print(f"ERREUR: {args.mask} est vide (alpha 0 partout) : rien a prouver", file=sys.stderr)
        return EXIT_INPUT

    state = get(args.url, "status")
    print(f"pont {state.get('plugin')}  modele {state.get('modelType')}  "
          f"ready {state.get('ready')}  dirty {state.get('dirty')}")
    if not state.get("ready") or not state.get("modelOpen"):
        print("ERREUR: aucun modele ouvert / pont pas pret (/open un modele d'abord)", file=sys.stderr)
        return EXIT_INPUT
    require_patch_bridge(args.url)

    transferable, image = resolve_skin(args.url, args.group)
    os.makedirs(out, exist_ok=True)     # ecrit seulement apres les controles : pas de dossier vide sur erreur
    magenta(np.ones_like(mask), f"{out}/probe_whole_magenta.png")
    magenta(mask, f"{out}/probe_mask_magenta.png")

    def shot(tag):
        path = f"{out}/probe_{tag}.png"      # chemin absolu obligatoire (/screenshot)
        status, body = post(args.url, "screenshot",
                            {"path": path, "width": args.width, "height": args.height, "clean": True})
        if status != 200:
            print(f"ERREUR: /screenshot {tag} -> {status} {body}", file=sys.stderr)
            sys.exit(EXIT_INPUT)
        return path

    def paint(path):
        status, body = post(args.url, "import_layer",
                            {"transferable": transferable, "image": image,
                             "path": path, "as_new_layer": "true"})
        if status != 200 or not isinstance(body, dict) or not body.get("ok", True):
            print(f"ERREUR: /import_layer {path} -> {status} {body}", file=sys.stderr)
            sys.exit(EXIT_INPUT)
        time.sleep(4)

    post(args.url, "camera", CAMERA)
    time.sleep(4)
    frames = {"BASE": shot("BASE")}
    for tag, path in (("W", f"{out}/probe_whole_magenta.png"), ("F", f"{out}/probe_mask_magenta.png")):
        time.sleep(3)
        paint(path)
        frames[tag] = shot(tag)
        post(args.url, "undo", {})
        time.sleep(3)

    def load(path):
        return np.array(Image.open(path).convert("RGB")).astype(np.int16)

    base = load(frames["BASE"])
    changed = {tag: np.abs(load(path) - base).max(axis=2) > DIFF_THRESHOLD
               for tag, path in frames.items() if tag != "BASE"}
    S, M = changed["W"], changed["F"]
    if not S.any():
        print("ERREUR: la texture pleine ne change aucun pixel -> mauvaise image/groupe/camera",
              file=sys.stderr)
        return EXIT_INPUT
    ratio, outside, skin_px, mask_px = coverage(S, M)
    print(f"S (peau visible, texture pleine) = {skin_px} px")
    print(f"M (masque magenta)               = {mask_px} px")
    print(f"couverture M/S                   = {ratio:.4f}   (seuil {args.min_ratio})")
    print(f"debordement (M hors S)           = {outside} px   (seuil 0)")

    left = post(args.url, "status", {})[1]
    if left.get("canUndo"):
        print(f"AVERTISSEMENT: canUndo=true apres les /undo, etat du modele a verifier", file=sys.stderr)

    ok = ratio >= args.min_ratio and outside == 0
    print("VERDICT:", "OK" if ok else "ECHEC")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())