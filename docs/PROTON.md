# VRoid MCP Bridge sous Linux avec Steam Proton

VRoid Studio n'existe qu'en version Windows. Steam Proton permet de le lancer sur
Linux ; ce document décrit l'installation et les adaptations apportées au pont MCP
pour que l'ensemble fonctionne.

```
Assistant (Linux) ──MCP stdio──> vroid_mcp.py (Linux)
                                      │ HTTP 127.0.0.1:7811
                                      ▼
                         VRoid Studio + BepInEx (préfixe Proton)
```

Le serveur MCP, Python et l'assistant restent **natifs sous Linux**. Seuls VRoid
Studio et le plugin BepInEx tournent dans le préfixe Proton. C'est le montage le
plus simple et le plus robuste : le réseau de Wine partage la boucle locale de
l'hôte, donc `127.0.0.1:7811` est accessible depuis Linux.

## Prérequis

- Steam et VRoid Studio installés (Steam app `1486350`).
- Un Proton récent : **Proton Experimental**, Proton 9 ou Proton-GE. Évitez un
  Wine système nu : BepInEx 6 IL2CPP y échoue souvent (récursion CoreLib).
- Python 3.9 ou plus, avec numpy et Pillow. L'installeur utilise le Python système
  s'il a ces bibliothèques, sinon il crée un venv et tente de les installer.
- VRoid Studio fermé pendant l'installation.

> Le préfixe Proton doit déjà exister. Si `~/.local/share/Steam/steamapps/compatdata/1486350/pfx`
> est absent, lancez VRoid une première fois via Steam, fermez-le, puis relancez
> l'installation.

## Installation (archive Linux)

1. Téléchargez `VRoidMcp-Linux-v<version>.tar.gz` depuis les releases GitHub.
2. Décompressez et lancez l'installeur :

```bash
tar xzf VRoidMcp-Linux-v<version>.tar.gz
cd VRoidMcp-Linux-v<version>
./install-linux.sh
```

3. Suivez les indications. À la fin, l'installeur affiche l'option de lancement
   Steam à ajouter. Pour l'écrire automatiquement (Steam fermé) :

```bash
./install-linux.sh --set-launch-options
```

L'option est :

```text
WINEDLLOVERRIDES="winhttp=n,b" %command%
```

Elle est indispensable : sans elle, Proton charge son propre `winhttp` et BepInEx
n'est jamais injecté.

4. Lancez VRoid Studio via Steam. Le premier démarrage après l'installation de
   BepInEx génère les assemblages d'interopérabilité : comptez plusieurs minutes,
   parfois davantage sous Wine. Ne tuez pas le processus pendant cette étape.

5. Vérifiez que le pont répond :

```bash
curl http://127.0.0.1:7811/status
```

puis, dans l'assistant, `vroid_status`. En mode Proton, la réponse contient un
champ `proton` avec le préfixe détecté.

## Installation depuis le dépôt

```bash
python3 installer/install_linux.py --build-plugin
```

`--build-plugin` compile `VRoidMcpBridge.dll` avec `dotnet` ; BepInEx doit avoir
déjà généré `BepInEx/interop` lors d'un premier lancement de VRoid. Sinon, passez
`--plugin /chemin/VRoidMcpBridge.dll` avec une DLL de release.

Options utiles :

```text
--game-dir <dossier>     dossier de VRoid Studio
--prefix <pfx>           préfixe Proton (sinon auto-détection)
--mcp-dir <dossier>      défaut : ~/.local/share/VRoidMcp
--plugin <dll>           plugin compilé
--bepinex-zip <zip>      archive BepInEx locale (sinon téléchargée et vérifiée)
--skip-bepinex           ne pas toucher à BepInEx
--force-bepinex          réinstaller BepInEx après sauvegarde
--python <exe>           interpréteur Python
--no-venv                ne pas créer de venv numpy/Pillow
--no-claude              ne pas déclarer dans Claude
--no-dsh                 ne pas déclarer dans DeepSeek Harness
--no-skill               ne pas installer le skill vroid-studio
--set-launch-options     écrire l'option dans localconfig.vdf (Steam fermé)
--uninstall              désinstaller
--remove-bepinex         retirer BepInEx (si installé par ce script)
--remove-data            retirer le serveur et le cache
--full-cleanup           tout retirer
```

## Chemins : ce qui change

Le plugin est un processus Windows : il ne comprend que les chemins Windows. Le
serveur MCP, lui, tourne sous Linux. `mcp_server/proton_paths.py` traduit les
chemins dans les deux sens, aux frontières JSON (`path`, `file`, `currentFile`) :

| Côté Linux | Côté VRoid / Proton |
|---|---|
| `/home/moi/modeles/konoha.vroid` | `Z:\home\moi\modeles\konoha.vroid` |
| `<pfx>/drive_c/users/steamuser/...` | `C:\users\steamuser\...` |
| `/mnt/data/export/konoha.vrm` | `Z:\mnt\data\export\konoha.vrm` |

Les objets personnalisés de VRoid sont dans le préfixe :

```text
~/.local/share/Steam/steamapps/compatdata/1486350/pfx/drive_c/users/steamuser/AppData/LocalLow/pixiv/VRoid Studio/custom_items/
```

soit `C:\users\steamuser\AppData\LocalLow\pixiv\VRoid Studio\custom_items\` pour le
plugin. La traduction est indispensable pour les icônes d'objets personnalisés,
`vroid_apply_custom`, les captures et les vignettes du cache.

### Variables d'environnement

| Variable | Rôle |
|---|---|
| `VROID_PROTON_PREFIX` | chemin du préfixe (`.../compatdata/1486350/pfx`) ; `off` pour désactiver |
| `VROID_PROTON_APPID` | app Steam (défaut `1486350`) |
| `VROID_WINE_DRIVES` | lecteurs supplémentaires, ex. `D=/mnt/data,E=/mnt/games` |
| `VROID_WINE_Z_DRIVE` | lettre du lecteur racine (défaut `Z`) |
| `VROID_STEAM_ROOT` | racine Steam pour l'auto-détection |
| `VROID_PRESET_CACHE` | dossier du cache des presets |

L'installeur écrit `VROID_PROTON_PREFIX` et `VROID_PRESET_CACHE` dans l'entrée MCP
de Claude et dans le connecteur DeepSeek Harness. Si le préfixe est déplacé,
corrigez ces valeurs ou laissez l'auto-détection les retrouver.

## Déclaration dans les assistants

L'installeur écrit :

- **Claude Code** : `~/.claude.json`, entrée `mcpServers.vroid` ;
- **Claude Desktop** : `~/.config/Claude/claude_desktop_config.json` si le dossier
  existe ;
- **DeepSeek Harness** : `~/.dsh/profiles/*/cordis.patch.yml`, entrée
  `@deepseek-ai/dsh-mcp-client`, avec les variables ci-dessus ;
- le skill `vroid-studio` dans `~/.claude/skills` et `~/.dsh/skills`.

Redémarrez l'assistant après l'installation.

## Dépannage

**`vroid_status` : VRoid Studio unreachable**

1. Vérifiez l'option de lancement Steam (section ci-dessus).
2. Vérifiez que VRoid a bien démarré jusqu'à l'écran des modèles.
3. Regardez `BepInEx/LogOutput.log` dans le dossier du jeu. Au premier lancement,
   BepInEx peut mettre longtemps à générer l'interop ; attendez.
4. Essayez Proton Experimental ou Proton-GE ; évitez Wine nu.
5. Vérifiez le port : `curl http://127.0.0.1:7811/status`.

**Le pont répond mais `vroid_open` ne trouve pas un fichier**

Le chemin doit être absolu et exister côté Linux. En mode Proton, il est converti
en `Z:\...`. Pour un fichier situé dans le préfixe, préférez un chemin Linux
(`.../pfx/drive_c/...`) : il sera converti en `C:\...`. Vérifiez aussi que
`VROID_PROTON_PREFIX` pointe vers le bon préfixe.

**Les objets personnalisés n'ont pas d'icône**

Le cache lit `C:\users\steamuser\AppData\LocalLow\pixiv\VRoid Studio\custom_items`.
Si le préfixe est correct, `vroid_preset_cache_sync` doit les voir. Sinon, lancez
`vroid_status` et vérifiez le champ `proton`.

**Les vignettes ou retouches de textures échouent**

numpy et Pillow manquent dans le Python utilisé par le serveur. Installez-les dans
l'environnement enregistré, ou relancez l'installeur sans `--no-venv`.

**Steam a réécrit les options de lancement**

Steam peut réécrire `localconfig.vdf` quand il quitte. Fermez Steam, relancez
`./install-linux.sh --set-launch-options`, ou collez l'option à la main.

**Après une mise à jour de VRoid**

Steam peut remplacer des fichiers du jeu. Vérifiez que BepInEx est toujours en
place et que `BepInEx/interop` correspond à la nouvelle version ; au besoin,
relancez VRoid une fois puis l'installeur. Le plugin peut devoir être reconstruit
si VRoid change d'API.

## Désinstallation

```bash
./install-linux.sh --uninstall
```

Par défaut, le plugin est retiré, les entrées Claude/DSH et le skill sont retirés,
mais BepInEx et le cache sont conservés. Pour tout retirer :

```bash
./install-linux.sh --uninstall --full-cleanup
```

## Notes techniques

- Le plugin n'utilise pas `HttpListener` : sous Wine/Proton, HTTP.sys accepte la
  première requête puis ne répond plus (le port écoute, mais les requêtes
  suivantes restent vides). `HttpBridge` embarque un petit serveur HTTP sur
  `TcpListener`, qui fonctionne avec le réseau de Wine.
- La traduction des chemins ne touche qu'aux champs `path`, `file` et
  `currentFile` ; les chemins logiques (`Face/Eyes/...`) restent inchangés.
- BepInEx 6 IL2CPP génère ses assemblages d'interop au premier lancement ; le
  dossier `BepInEx/interop` peut être supprimé pour les régénérer.
- Le test de bout en bout a été fait avec Proton Experimental et Proton-GE :
  ouverture d'un `.vroid`, sauvegarde, capture et export VRM vers des chemins
  Linux.

## Limites connues

- VRoid Studio reste une application Windows : l'interface, les dialogues de
  fichiers et l'éventuelle intégration navigateur (VRoid Hub) passent par Wine.
- Le support des tablettes graphiques et de la pression du stylet dépend de Wine.
- Les mises à jour de Proton ou de VRoid peuvent casser l'injection BepInEx.
- L'installation est prévue pour x86_64 ; Steam Deck fonctionne en principe, mais
  l'éditeur VRoid reste peu confortable sur un petit écran.
- Aucun support officiel de pixiv pour Proton : ce mode est communautaire.
