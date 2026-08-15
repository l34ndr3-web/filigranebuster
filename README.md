# filigranebuster

Détecte et retire les filigranes (watermarks) de toutes les images d'un
répertoire — en ligne de commande ou via une interface graphique de
sélection de zone.

Le cœur de la détection/suppression (`remove_watermark.py`, OpenCV + NumPy)
est portable. L'interface graphique (`gui.py`, pywebview) et `build.bat`
ciblent Windows.

## Installation

Python 3.10+ requis.

```bash
pip install -r requirements.txt
```

## Interface graphique (sélection de zone à la souris)

```bash
python gui.py
```

Fenêtre native (pywebview) où l'on choisit un dossier source et un dossier de
sortie, on **dessine directement sur l'image** le rectangle du filigrane
(glisser pour tracer, glisser l'intérieur pour déplacer, les coins pour
redimensionner), on voit l'aperçu du résultat en direct, puis on lance le
traitement sur tout le dossier. La zone dessinée sert soit de région exacte à
effacer (mode « Zone exacte »), soit de zone de recherche pour la détection
automatique (mode « Détection auto »). Chaque image du dossier garde sa propre
zone (utile si le filigrane ne tombe pas exactement au même endroit), et la
touche **S** permet d'exclure une image du traitement.

Pour un exécutable autonome (voir *Build* plus bas) :
`dist\filigranebuster-gui\filigranebuster-gui.exe`.

## Usage en ligne de commande

```bash
python remove_watermark.py <dossier_entree> <dossier_sortie> [options]
```

Traite toutes les images (`.jpg .jpeg .png .bmp .tif .tiff .webp`) du dossier
d'entrée et écrit les versions nettoyées dans le dossier de sortie (même noms
de fichiers).

## Modes de détection (`--mode`)

- **`auto`** (par défaut) : essaie d'abord `multi`, puis retombe sur `color`
  image par image si aucune zone stable n'est trouvée.
- **`multi`** : compare toutes les images de même dimension pour repérer une
  zone quasi identique sur l'ensemble du lot (typique d'un logo/texte
  toujours placé au même endroit). Nécessite au moins 3 images de même
  taille partageant le même filigrane — plus il y a d'images, plus la
  détection est fiable.
- **`color`** : détection par image basée sur la luminosité/les contours,
  efficace pour les filigranes clairs et semi-transparents (texte ou logo
  blanc/gris). Réglable avec `--color-min/--color-max`.
- **`rect`** : vous connaissez déjà la position du filigrane, indiquez sa
  boîte englobante avec `--rect x,y,w,h` (appliquée à toutes les images).
  C'est le mode le plus fiable quand la position est fixe et connue.

## Flux de travail recommandé

Les filigranes varient énormément ; avant de traiter tout un lot, prévisualisez
le masque détecté :

```bash
python remove_watermark.py photos/ masks/ --mode auto --mask-only
```

Inspectez les fichiers `*.mask.png` produits (blanc = zone qui sera effacée),
ajustez les paramètres si besoin (`--std-percentile`, `--edge-consistency`,
`--color-min/--color-max`, `--region`), puis relancez sans `--mask-only`.

## Suppression

La suppression se fait par *inpainting* (OpenCV `--inpaint-method telea|ns`),
qui reconstitue la zone masquée à partir des pixels environnants. Le résultat
dépend fortement du type de filigrane et du contenu de l'image :

- filigrane simple sur fond plat/lisse → très bon résultat
- filigrane sur fond texturé/complexe → résidu visible possible, augmenter
  `--dilate` ou `--inpaint-radius` peut aider, mais un fond très détaillé
  reste difficile à reconstruire parfaitement

## Exemples

```bash
# Détection automatique, mode par défaut
python remove_watermark.py photos/ propre/

# Position connue et fixe
python remove_watermark.py photos/ propre/ --mode rect --rect 20,20,220,60

# Filigrane clair, restreindre la recherche au coin bas droit
python remove_watermark.py photos/ propre/ --mode color --region 800,600,300,150

# Prévisualiser uniquement les masques détectés
python remove_watermark.py photos/ masks/ --mask-only
```

Voir `python remove_watermark.py --help` pour la liste complète des options.

## Build (exécutables autonomes)

```bash
build.bat
```

Produit deux exécutables via PyInstaller (aucune installation Python requise
pour les utiliser) :
- `dist\filigranebuster.exe` — ligne de commande (`remove_watermark.py`)
- `dist\filigranebuster-gui\filigranebuster-gui.exe` — interface graphique

## Licence

[MIT](LICENSE)
