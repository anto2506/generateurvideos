# Générateur de vidéos — voix off et sous-titres

Une application web locale, en français, pour transformer un texte en vidéo MP4 avec une voix off et des sous-titres incrustés à l'écran.

- L'utilisateur écrit ou colle son script.
- Il choisit une voix française, un format (vertical 9:16 ou horizontal 16:9) et un fond animé.
- Le serveur crée la voix avec `edge-tts`, génère les sous-titres SRT, puis monte la vidéo avec `ffmpeg`.
- La page affiche un aperçu et propose le téléchargement du MP4 et du fichier SRT.

Aucune clé API n'est nécessaire pour le fonctionnement de base. Aucun compte, aucune base de données.

## Prérequis

- **Python 3.10 ou plus récent** (testé avec Python 3.12).
- **ffmpeg et ffprobe** installés et accessibles dans le `PATH`. La compilation de ffmpeg doit inclure le filtre `subtitles` (libass). C'est le cas des versions usuelles.
- **Internet** : `edge-tts` utilise le service de voix en ligne de Microsoft Edge. Le texte est envoyé à ce service.
- La police des sous-titres (`DejaVu Sans Bold`) est téléchargée automatiquement au premier rendu (environ 700 Ko) depuis la version officielle 2.37, puis mise en cache dans `app/assets/fonts/`. Il faut donc Internet au premier rendu, ce qui est déjà le cas pour la voix. La licence est fournie dans `app/assets/fonts/LICENSE-DejaVu.txt`.

Installation de ffmpeg selon le système :

```bash
# Debian / Ubuntu
sudo apt install ffmpeg

# macOS (avec Homebrew)
brew install ffmpeg

# Windows (avec winget)
winget install Gyan.FFmpeg
```

Vérifie ensuite :

```bash
ffmpeg -version
ffprobe -version
```

Si `ffmpeg` ou `ffprobe` n'est pas dans le `PATH`, indique leurs chemins dans `.env` avec `FFMPEG_BIN` et `FFPROBE_BIN`.

## Installation et lancement

Depuis la racine du projet :

```bash
python -m venv .venv

# Linux / macOS
source .venv/bin/activate

# Windows (PowerShell)
# .venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Ouvre ensuite **http://localhost:8000** dans ton navigateur.

Sous Windows, remplace `cp .env.example .env` par `copy .env.example .env`.

Pour lancer sur un autre port, change `--port`. Pour un test rapide, tu peux aussi faire :

```bash
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### Vérifier que le serveur fonctionne

```bash
curl http://localhost:8000/api/health
```

La réponse contient `"status": "ok"` si ffmpeg et ffprobe sont trouvés.

## Configuration

Le fichier `.env` se trouve à la racine du projet. Il est ignoré par Git. Toutes les variables sont facultatives :

| Variable | Rôle | Défaut |
| --- | --- | --- |
| `FFMPEG_BIN` | Chemin vers le binaire ffmpeg | ffmpeg du `PATH` (ou `.tools/ffmpeg/ffmpeg` s'il existe) |
| `FFPROBE_BIN` | Chemin vers le binaire ffprobe | ffprobe du `PATH` (ou `.tools/ffmpeg/ffprobe` s'il existe) |
| `MAX_TEXT_CHARS` | Longueur maximale du texte | `2000` |
| `DATA_DIR` | Dossier des fichiers temporaires et des vidéos | `data` |
| `AI_VIDEO_PROVIDER` | Fournisseur d'images ou de vidéos IA, plus tard | vide |
| `AI_VIDEO_API_KEY` | Clé du fournisseur IA, plus tard | vide |

## Clé API plus tard

Aucun fournisseur d'IA n'est branché pour l'instant : le fond est un dégradé animé produit par ffmpeg. Les variables `AI_VIDEO_PROVIDER` et `AI_VIDEO_API_KEY` sont réservées à un usage futur.

Quand le fournisseur sera choisi :

1. Mets la clé dans le fichier `.env`, à la racine du projet, jamais dans le code :

   ```dotenv
   AI_VIDEO_PROVIDER=nom-du-fournisseur
   AI_VIDEO_API_KEY=ta_cle_privee
   ```

2. Ajoute l'appel au fournisseur dans `app/render.py`, dans la fonction `_render_video`, à l'endroit signalé par le commentaire « Point d'extension IA ». Le fond doit être une image ou une vidéo aux dimensions du format choisi ; le reste de la chaîne (voix, sous-titres, incrustation, MP4) ne change pas.

3. Ne commit jamais `.env`. Le fichier `.env.example` ne contient que des noms de variables, sans valeur secrète.

Dans Freebuff Cloud, utilise les secrets du projet (Settings → Project settings → Secrets) pour `AI_VIDEO_API_KEY` quand le fournisseur sera branché.

## Formats, voix et rendu

- **Formats** : vertical `720 × 1280` (9:16) et horizontal `1280 × 720` (16:9).
- **Voix** : 11 voix françaises (France, Canada, Belgique, Suisse). La voix par défaut est `fr-FR-DeniseNeural`. La liste est dans `app/options.py`.
- **Fonds** : quatre dégradés animés (Aurore violette, Bleu océan, Coucher de soleil, Vert émeraude). Le fond est généré par ffmpeg, sans image externe.
- **Sous-titres** : le texte est découpé en phrases courtes (deux lignes maximum). Les temps sont calés sur les horodatages des mots renvoyés par `edge-tts`, avec un calcul de secours si ces horodatages manquent.
- **Fichiers produits** : `subtitles.srt` (téléchargeable) et `subtitles.ass` (utilisé pour l'incrustation), puis `video.mp4` en H.264 + AAC.
- **Traitement** : un seul rendu à la fois, cinq travaux peuvent attendre au maximum. Les fichiers sont dans `data/jobs/` et les dossiers de plus de 24 heures sont supprimés au démarrage du serveur.

## Comment ça marche

1. `POST /api/jobs` avec `text`, `voice`, `format` et `theme` crée un travail et renvoie son identifiant.
2. `GET /api/jobs/{id}` donne l'état : `queued`, `voice`, `subtitles`, `render`, `done` ou `error`.
3. `GET /api/jobs/{id}/video` sert l'aperçu de la vidéo ; avec `?download=1`, le fichier est proposé en téléchargement.
4. `GET /api/jobs/{id}/subtitles` télécharge le fichier SRT.
5. `GET /api/options` fournit les voix, formats et fonds à la page.

Les états et les fichiers des travaux sont gardés en mémoire et sur le disque local. Un redémarrage du serveur efface la liste des travaux en cours ; il faut alors relancer une génération.

## Limites et sécurité

- Application prévue pour un usage **local**. Il n'y a ni compte ni mot de passe : ne l'expose pas tel quel sur Internet.
- Le texte est envoyé au service de voix en ligne de Microsoft Edge. `edge-tts` est gratuit mais non officiel : une panne ou une coupure Internet peut empêcher la création de la voix.
- La durée de génération dépend de la longueur du texte et de la machine. Un texte court se rend en quelques dizaines de secondes.
- Les fichiers générés ne sont pas garantis après 24 heures.
- Aucune clé secrète n'est présente dans le dépôt. `.env` et `data/` sont ignorés par Git.

## Structure du projet

```text
.
├── app/
│   ├── main.py          # serveur FastAPI, routes et suivi des travaux
│   ├── render.py        # voix, sous-titres SRT/ASS et montage ffmpeg
│   ├── options.py       # voix, formats et fonds proposés
│   ├── config.py        # lecture de .env et chemins
│   └── assets/fonts/    # licence DejaVu + police téléchargée au premier rendu
├── src/
│   ├── main.js          # comportement de la page
│   ├── style.css        # styles (pensés pour téléphone)
│   └── favicon.svg
├── index.html           # page unique en français
├── requirements.txt
├── .env.example
└── README.md
```

## Licence de la police

`app/assets/fonts/DejaVuSans-Bold.ttf` n'est pas stockée dans le dépôt : elle est téléchargée automatiquement au premier rendu depuis la version 2.37 des polices DejaVu, puis mise en cache localement (ce fichier est ignoré par Git). La licence est fournie dans `app/assets/fonts/LICENSE-DejaVu.txt`.
