# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "pillow"]
# ///
"""Masque final = masque d'ilots UV (rasterise) UNION les trous hors maillage guide.

Pourquoi ajouter les trous
--------------------------
`/mesh_uv` + `uv_from_vrm.py` donnent les ilots UV de l'editeur : la texture editee les
echantillonne, donc ils sont certainement de la peau. Mais ils n'en couvrent qu'une partie
(body 80.6 %, face 82.4 %) parce que le maillage vivant a ete remodele : certaines zones que
le rendu echantillonne vraiment ne tombent dans aucun ilot rasterise.

On ne peut pas prendre les ilots guides pour preuve : le PNG officiel de VRoid
(`/uv_guide`) est un **fil de fer de modele** -- son alpha vaut 255 uniquement sur les traits
(25.7 % body / 24.6 % face), zero a l'interieur des ilots **et** a l'exterieur, et ses ilots ne
coincident pas avec les notres (le guide contient des ilots d'ongles que ce modele n'a pas).
Il sert donc de **reference de structure**, jamais de couverture.

D'ou la definition retenue : un trou = pixel qui n'est ni dans le masque rasterise, ni sur un
trait du guide. Mesure sur le rendu (mask_body_final / mask_face_final importes en magenta) :
ces trous **sont de la peau a l'ecran** -- M/S = 0.9983 et 0 pixel de debordement. Concretement :
  body  80.6 % (ilots) + 12.2 % (trous) = 92.8 %
  face  82.4 % (ilots) +  6.1 % (trous) = 88.5 %
Le complement (traits du guide hors masque, ~7 % body) est exclu : c'est la, et seulement la,
qu'une couleur importee ne change rien a l'ecran.

Sorties (dans --out)
--------------------
  mask_<nom>_final.png   alpha 255 = a repeindre (ilots + trous), 0 = a laisser
  diag_<nom>_final.png   diagnostic 3 couleurs : vert = ilots, rouge sombre = trous ajoutes,
                         bleu clair = traits du guide exclus

usage :
  python tools/make_final_mask.py --mask outputs/vroid/mcp-patch/uv/mask_body_2048.png \\
      --guide "outputs/vroid/mcp-patch/uv/guide_body/*.high.png" --name body \\
      --out outputs/vroid/mcp-patch/uv

Code de sortie : 0 ok, 3 entree inutilisable (--mask / --guide absent, taille incoherente).
"""

import argparse
import glob
import os
import sys

import numpy as np
from PIL import Image

# Code de sortie « entree utilisateur / environnement » : chemin absent, taille incoherente.
EXIT_INPUT = 3


def fail(message):
    """Erreur utilisateur : une ligne sur stderr, code EXIT_INPUT, pas de traceback."""
    print(f"ERREUR: {message}", file=sys.stderr)
    sys.exit(EXIT_INPUT)


def alpha_of(path, size=None):
    """Alpha booleen d'un PNG ; on verifie la taille attendue si elle est connue."""
    if not os.path.isfile(path):
        fail(f"{path} introuvable (verifiez --mask / --guide)")
    img = Image.open(path).convert("RGBA")
    if size is not None and img.size != (size, size):
        fail(f"{path}: {img.size[0]}x{img.size[1]} px, attendu {size}x{size}")
    return np.array(img)[..., 3] > 0


def guide_lines(pattern, size):
    """Traits du guide VRoid (alpha>0), union si le glob en ramene plusieurs."""
    paths = sorted(glob.glob(pattern))
    if not paths:
        fail(f"aucun guide ne correspond a {pattern!r} (--guide attend un PNG, glob accepte)")
    lines = np.zeros((size, size), dtype=bool)
    for path in paths:
        lines |= alpha_of(path, size)
    return lines, paths


def final_mask(mask, lines):
    """(a repeindre, trous) : ilots UNION tout ce qui n'est ni ilot ni trait du guide."""
    gap = ~mask & ~lines
    return mask | gap, gap


def write_mask(mask, path):
    img = np.zeros((mask.shape[0], mask.shape[1], 4), np.uint8)
    img[..., :3] = 255
    img[..., 3] = np.where(mask, 255, 0)
    Image.fromarray(img, "RGBA").save(path)


def write_diag(mask, gap, lines, path):
    img = np.zeros((mask.shape[0], mask.shape[1], 3), np.uint8)
    img[mask] = (0, 200, 0)          # vert : ilots rasterises
    img[gap] = (110, 0, 0)           # rouge sombre : trous ajoutes
    img[lines] = (130, 190, 235)     # bleu clair : traits du guide, exclus (gagne en dernier)
    Image.fromarray(img, "RGB").save(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mask", required=True, help="masque d'ilots (mask_<nom>_<taille>.png)")
    ap.add_argument("--guide", required=True, help="PNG de guide VRoid (glob accepte)")
    ap.add_argument("--name", default="body", help="nom de sortie (body / face)")
    ap.add_argument("--size", type=int, help="taille attendue (deduite du masque si omise)")
    ap.add_argument("--out", default=".", help="dossier de sortie")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.mask):
        fail(f"{args.mask} introuvable (--mask attend un PNG alpha 255 = a repeindre)")
    mask = alpha_of(args.mask)
    size = args.size or mask.shape[0]
    if mask.shape != (size, size):
        fail(f"--size {size} incoherent avec {args.mask} ({mask.shape[0]} px)")
    lines, guide_paths = guide_lines(args.guide, size)

    final, gap = final_mask(mask, lines)
    os.makedirs(args.out, exist_ok=True)
    path_mask = os.path.join(args.out, f"mask_{args.name}_final.png")
    path_diag = os.path.join(args.out, f"diag_{args.name}_final.png")
    write_mask(final, path_mask)
    write_diag(mask, gap, lines, path_diag)

    total = final.size
    print(f"{args.name}: {size}x{size}  guide = {', '.join(os.path.basename(p) for p in guide_paths)}")
    print(f"  ilots  {100.0 * mask.sum() / total:6.2f} %")
    print(f"  trous  {100.0 * gap.sum() / total:6.2f} %  (hors masque et hors traits du guide)")
    print(f"  final  {100.0 * final.sum() / total:6.2f} %  (exclus : traits du guide hors masque "
          f"{100.0 * (lines & ~mask).sum() / total:5.2f} %)")
    print(f"-> {path_mask}")
    print(f"-> {path_diag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())