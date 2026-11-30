"""Masque d'ilots UV pour VRoid Studio (peau du corps 2048^2, peau du visage 1024^2).

Trois sources, un format de sortie :

- `--mesh-uv <dir>` : rastersise les UV de l'espace texture de l'EDITEUR, tels que les exporte le
  pont (`/uv_guide` ecrit uv_*.uv.f32 / uv_*.tri.u32 depuis le maillage vivant). Source de
  reference : ce sont ces UV que la texture editee echantillonne.
- `--vrm <fichier.vrm>` : meme travail depuis les primitives du .vrm exporte (glTF binaire).
  Voie de secours sans plugin ; sur nos modeles les UV y sont identiques a ceux de l'editeur.
- `--guide <guide.png>` : PNG officiel de VRoid (`vroid_get_uv_guide`). Son alpha vaut 255 sur
  les traits du maillage, 0 ailleurs : c'est le dessin de structure (la « version contour »),
  pas un remplissage. Il sert aussi de repere pour verifier le masque.

Sorties (dans --out) :
  mask_<nom>_<taille>.png    alpha 255 dans les ilots, 0 dehors (RGB blanc) -> masque d'inpainting
  outline_<nom>_<taille>.png traits du guide VRoid, ou contour du masque si pas de guide

Ce script ne produit que le masque d'ilots. Pour le masque a repeindre effectivement (ilots UNION
trous hors fil de fer), enchainer `tools/make_final_mask.py`, puis prouver sur le rendu avec
`tools/probe_uv_mask.py`.

usage (depuis la racine de ce depot) :
  python tools/uv_from_vrm.py --mesh-uv <dir uv_guide> --out <dir sortie>
  python tools/uv_from_vrm.py --vrm <fichier.vrm> --out <dir sortie>
  python tools/uv_from_vrm.py --guide "<dir>/*.high.png" --name body --size 2048 --out <dir sortie>
"""

import argparse
import glob
import json
import os
import struct
import sys

import numpy as np
from PIL import Image

# Materiau VRoid -> (nom de sortie, taille du masque)
SKIN_MATERIALS = {
    "Body_00_SKIN": ("body", 2048),
    "Face_00_SKIN": ("face", 1024),
}

# Code de sortie « entree utilisateur / environnement » : chemin absent, glob sans resultat.
EXIT_INPUT = 3


def fail(message):
    """Erreur utilisateur : une ligne sur stderr, code EXIT_INPUT, pas de traceback."""
    print(f"ERREUR: {message}", file=sys.stderr)
    sys.exit(EXIT_INPUT)


COMPONENTS = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16,
              5125: np.uint32, 5126: np.float32}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def read_glb(path):
    """(gltf json, bin chunk) d'un .vrm / .glb."""
    blob = open(path, "rb").read()
    magic, version, total = struct.unpack("<III", blob[:12])
    if magic != 0x46546C67:
        raise ValueError(f"not a glb/vrm file: {path}")
    offset, json_chunk, bin_chunk = 12, None, b""
    while offset < total:
        length, kind = struct.unpack("<II", blob[offset:offset + 8])
        data = blob[offset + 8:offset + 8 + length]
        if kind == 0x4E4F534A:
            json_chunk = json.loads(data.decode("utf-8"))
        elif kind == 0x004E4942:
            bin_chunk = data
        offset += 8 + length
    if json_chunk is None:
        raise ValueError(f"no JSON chunk in {path}")
    return json_chunk, bin_chunk


def accessor(gltf, binary, index):
    acc = gltf["accessors"][index]
    view = gltf["bufferViews"][acc["bufferView"]]
    dtype = np.dtype(COMPONENTS[acc["componentType"]])
    width = WIDTH[acc["type"]]
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = view.get("byteStride") or dtype.itemsize * width
    count = acc["count"]
    if stride == dtype.itemsize * width:
        flat = np.frombuffer(binary, dtype=dtype, count=count * width, offset=start)
        return flat.reshape(count, width) if width > 1 else flat
    rows = [np.frombuffer(binary, dtype=dtype, count=width, offset=start + i * stride)
            for i in range(count)]
    return np.stack(rows)


def rasterize(uv, triangles, size):
    """Masque booleen : remplit chaque triangle UV (v vers le bas, comme les PNG)."""
    mask = np.zeros((size, size), dtype=bool)
    uv = uv.astype(np.float64)
    px = uv[:, 0] * size
    py = uv[:, 1] * size
    for a, b, c in triangles:
        xs = (px[a], px[b], px[c])
        ys = (py[a], py[b], py[c])
        x0, x1 = int(np.floor(min(xs))), int(np.ceil(max(xs)))
        y0, y1 = int(np.floor(min(ys))), int(np.ceil(max(ys)))
        x0, y0 = max(x0, 0), max(y0, 0)
        x1, y1 = min(x1, size), min(y1, size)
        if x1 <= x0 or y1 <= y0:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        d = (ys[1] - ys[2]) * (xs[0] - xs[2]) + (xs[2] - xs[1]) * (ys[0] - ys[2])
        if abs(d) < 1e-12:
            continue
        w0 = ((ys[1] - ys[2]) * (gx - xs[2]) + (xs[2] - xs[1]) * (gy - ys[2])) / d
        w1 = ((ys[2] - ys[0]) * (gx - xs[2]) + (xs[0] - xs[2]) * (gy - ys[2])) / d
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -0.02) & (w1 >= -0.02) & (w2 >= -0.02)
        mask[y0:y1, x0:x1] |= inside
    return mask


def masks_from_vrm(path):
    gltf, binary = read_glb(path)
    materials = [m.get("name", "") for m in gltf.get("materials", [])]
    found = {}
    for mesh in gltf["meshes"]:
        for prim in mesh["primitives"]:
            attrs = prim["attributes"]
            name = materials[prim["material"]] if "material" in prim else ""
            target = None
            for suffix, spec in SKIN_MATERIALS.items():
                if suffix in name:
                    target = spec
            if target is None or "TEXCOORD_0" not in attrs or "indices" not in prim:
                continue
            out_name, size = target
            uv = accessor(gltf, binary, attrs["TEXCOORD_0"])
            idx = accessor(gltf, binary, prim["indices"]).astype(np.int64).reshape(-1, 3)
            mask = rasterize(uv, idx, size)
            found[out_name] = ((found[out_name][0] | mask), size) if out_name in found else (mask, size)
    return found


def masks_from_mesh_uv(directory):
    """Masques depuis les dumps UV de l'editeur (uv_*.uv.f32 + uv_*.tri.u32 ecrits par /uv_guide)."""
    found = {}
    for tri_path in sorted(glob.glob(os.path.join(directory, "*.tri.u32"))):
        base = tri_path[: -len(".tri.u32")]
        uv_path = base + ".uv.f32"
        if not os.path.exists(uv_path):
            continue
        uv = np.fromfile(uv_path, dtype=np.float32).reshape(-1, 2)
        triangles = np.fromfile(tri_path, dtype=np.uint32).reshape(-1, 3).astype(np.int64)
        name, size = ("face", 1024) if "_face" in base.lower() else ("body", 2048)
        mask = rasterize(uv, triangles, size)
        found[name] = ((found[name][0] | mask), size) if name in found else (mask, size)
    return found


def dilate(mask, rounds):
    m = mask.copy()
    for _ in range(rounds):
        grown = m.copy()
        grown[:, 1:] |= m[:, :-1]
        grown[:, :-1] |= m[:, 1:]
        grown[1:, :] |= m[:-1, :]
        grown[:-1, :] |= m[1:, :]
        m = grown
    return m


def outline_of(mask, width=2):
    """Contour interieur du masque, epaissi de `width` pixels."""
    return mask & ~(~dilate(~mask, width))


def write_alpha(mask, path):
    img = np.zeros((mask.shape[0], mask.shape[1], 4), np.uint8)
    img[..., :3] = 255
    img[..., 3] = np.where(mask, 255, 0)
    Image.fromarray(img, "RGBA").save(path)


def report_wireframe(mask, wireframe, label):
    """Part du dessin de structure VRoid qui tombe dans le masque (0..1)."""
    inside = np.count_nonzero(wireframe & mask) / max(np.count_nonzero(wireframe), 1)
    near = np.count_nonzero(wireframe & dilate(mask, 4)) / max(np.count_nonzero(wireframe), 1)
    print(f"  {label}: wireframe inside mask {100.0 * inside:.1f} % "
          f"({100.0 * near:.1f} % within 4 px)")
    return inside


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mesh-uv", dest="mesh_uv", help="dossier des dumps UV de l'editeur (uv_*.uv.f32)")
    ap.add_argument("--vrm", help=".vrm/.glb exporte : rastersise les UV")
    ap.add_argument("--guide", help="PNG de guide UV VRoid (glob accepte)")
    ap.add_argument("--name", default="body", help="nom de sortie du mode --guide (body/face)")
    ap.add_argument("--size", type=int, default=2048, help="taille attendue du guide")
    ap.add_argument("--out", default="outputs/vroid/mcp-patch/uv")
    args = ap.parse_args(argv)

    if args.mesh_uv and not os.path.isdir(args.mesh_uv):
        fail(f"--mesh-uv {args.mesh_uv} n'est pas un dossier (il doit contenir uv_*.uv.f32)")
    if args.vrm and not os.path.isfile(args.vrm):
        fail(f"--vrm {args.vrm} introuvable")
    guide_paths = sorted(glob.glob(args.guide)) if args.guide else []
    if args.guide and not guide_paths:
        fail(f"--guide {args.guide} ne correspond a aucun PNG (glob accepte)")

    os.makedirs(args.out, exist_ok=True)
    produced, wireframe = {}, {}

    if args.mesh_uv:
        for name, (mask, size) in sorted(masks_from_mesh_uv(args.mesh_uv).items()):
            produced[name] = (mask, size)
            print(f"mesh-uv {name}: {size}x{size}, {np.count_nonzero(mask)} px ({100.0 * mask.mean():.1f} %)")
    if args.vrm:
        for name, (mask, size) in sorted(masks_from_vrm(args.vrm).items()):
            produced[name] = (mask, size)
            print(f"vrm {name}: {size}x{size}, {np.count_nonzero(mask)} px ({100.0 * mask.mean():.1f} %)")
    if guide_paths:
        for path in guide_paths:
            alpha = np.array(Image.open(path).convert("RGBA"))[..., 3] > 0
            if alpha.shape[0] != args.size:
                print(f"  guide {os.path.basename(path)}: {alpha.shape[1]} px ignored (expected {args.size})")
                continue
            name = args.name
            wireframe[name] = wireframe[name] | alpha if name in wireframe else alpha
            print(f"guide {os.path.basename(path)}: {args.size}x{args.size}, "
                  f"lines {100.0 * alpha.mean():.1f} % of image")

    if not produced and not wireframe:
        ap.error("nothing to do: pass --mesh-uv, --vrm and/or --guide")

    for name, (mask, size) in sorted(produced.items()):
        path_mask = os.path.join(args.out, f"mask_{name}_{size}.png")
        path_outline = os.path.join(args.out, f"outline_{name}_{size}.png")
        write_alpha(mask, path_mask)
        write_alpha(wireframe.get(name, outline_of(mask)), path_outline)
        print(f"-> {path_mask}")
        print(f"-> {path_outline}")
        if name in wireframe:
            report_wireframe(mask, wireframe[name], name)

    for name, lines in sorted(wireframe.items()):
        if name in produced:
            continue
        path_outline = os.path.join(args.out, f"outline_{name}_{args.size}.png")
        write_alpha(lines, path_outline)
        print(f"-> {path_outline}")
    return 0


if __name__ == "__main__":
    sys.exit(main())