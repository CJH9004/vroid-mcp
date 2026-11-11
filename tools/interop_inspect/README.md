# InteropInspect

Petit outil pour interroger les assemblages d'interop de VRoid Studio sans lancer le jeu.

## Pourquoi

VRoid est compilé en **IL2CPP** : le code est natif et les DLL générées par BepInEx
(`BepInEx/interop/*.dll`) ne contiennent que les **signatures** — pas de corps de méthode, donc
aucune chaîne littérale. C'est néanmoins suffisant pour répondre à la plupart des questions
qu'on se pose en écrivant le plugin :

- cette API existe-t-elle encore en 2.16 ?
- où est déclarée telle méthode, sur quel type ?
- quelles bibliothèques le jeu référence-t-il réellement ?

C'est ainsi qu'ont été trouvés `VRoid.Studio.Engine.ViewModel.GetUVGuideTexturePNGBytes`
(le layout UV en PNG), la pile `Xamarin.Forms` de l'interface, et le fait que tous les
matériaux exportés portent une `normalTexture`.

## Usage

```bash
cd tools/interop_inspect

# Références d'assemblage (versions réelles des dépendances)
dotnet run -- refs ~/vroid-build/game/BepInEx/interop/VRoid.Studio.dll

# Types, méthodes et propriétés dont le nom contient un motif
dotnet run -- find UVGuide ~/vroid-build/game/BepInEx/interop/VRoid.Studio.dll
dotnet run -- find TextureSource ~/vroid-build/game/BepInEx/interop/*.dll
```

Le dossier d'assemblages se crée en installant le plugin dans une instance VRoid : BepInEx
génère `BepInEx/interop/`. Sur une machine de build sans VRoid, on peut copier les DLL
nécessaires (`BepInEx/core` + `BepInEx/interop`) ailleurs et passer le chemin en argument.

## Limites

- Pas de corps de méthode : on ne peut pas lire la logique ni les chaînes littérales
  (extensions de fichiers, messages). Pour cela il faudrait `global-metadata.dat` du jeu.
- Les numéros de version des assemblages Unity sont souvent `0.0.0.0` ; seules les
  bibliothèques tierces (`Unity.InputSystem 1.14.2.0`, `Google.Protobuf 3.24.4.0`…) sont
  informatives.
