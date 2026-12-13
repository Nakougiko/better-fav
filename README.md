# Better Fav

[![CI](https://github.com/Nakougiko/better-fav/actions/workflows/ci.yml/badge.svg)](https://github.com/Nakougiko/better-fav/actions/workflows/ci.yml)
[![Licence : AGPL-3.0](https://img.shields.io/badge/licence-AGPL--3.0-blue.svg)](LICENSE)

**Français** · [English](README.en.md)

**Tes TikToks enregistrés, enfin utiles.** Partage une vidéo depuis ton téléphone : Better Fav
la télécharge, la transcrit sur ta propre machine, en écrit un résumé concret avec ses points
clés, la range par thèmes et te permet de la retrouver avec tes propres mots. Auto-hébergé,
un seul conteneur.

![La bibliothèque, avec les fiches récentes et celles à ressortir](docs/screenshots/library.png)

## Ce que ça fait

- **Un partage, et c'est tout.** Depuis la feuille de partage de l'iPhone, depuis la page, ou
  en important l'export de tes données TikTok. Chaque lien est téléchargé, transcrit avec
  Whisper (sur ton processeur) et résumé.
- **Une vraie fiche par vidéo :** titre, résumé, points clés, thèmes, tes notes, la
  transcription, et la vidéo elle-même si tu la gardes.
- **Retrouve avec tes mots.** La recherche porte sur tout le texte (transcriptions comprises)
  et sur le sens : « rendre mon site plus premium » trouve « conseils de typographie et
  d'espacement ».
- **Ce que tu avais oublié revient.** L'accueil fait ressortir les fiches jamais ouvertes.
- **Les doublons regroupés.** Le même conseil enregistré chez trois créateurs devient une
  seule fiche.
- **Interroge-la depuis ton assistant IA.** Better Fav est un serveur MCP : Claude, Cursor ou
  VS Code peuvent chercher dans tes favoris.
- **Une bibliothèque qui reste rangée.** Renomme et fusionne les thèmes, agis sur plusieurs
  fiches à la fois, importe tes « Enregistrés » Instagram et allège les vidéos déjà gardées.
- **Tes données restent chez toi.** SQLite sur ton disque, export Markdown et JSON,
  sauvegarde quotidienne.
- **En français ou en anglais**, selon ton navigateur ou **Réglages → Avancé**.

| Une fiche | Sur téléphone |
| --- | --- |
| ![Une fiche](docs/screenshots/item.png) | ![La même fiche sur téléphone](docs/screenshots/phone.png) |

## Installer

```sh
mkdir better-fav && cd better-fav
curl -O https://raw.githubusercontent.com/Nakougiko/better-fav/main/compose.yaml
docker compose up -d
```

Ouvre http://localhost:8000 : un assistant de démarrage te demande comment protéger les pages
(un mot de passe, ou ton propre proxy d'authentification), quelle IA écrit les résumés et
quand les vidéos sont analysées. Tout se change ensuite dans **Réglages**.

La première vidéo télécharge le modèle Whisper (environ 500 Mo pour `small`) ; la recherche
par le sens télécharge son propre modèle (environ 0,5 Go) au premier démarrage.

Pour préconfigurer une instance (déploiement automatisé, gestionnaire de secrets), copie
[`.env.example`](.env.example) en `.env` : toutes les variables sont facultatives et
commencent par `BF_`.

## Les résumés

- **Claude** (par défaut) : une clé d'API Anthropic. Avec Claude Haiku, un résumé coûte
  environ un dixième de centime ; l'onglet **Utilisation** montre ce que tu as vraiment
  dépensé.
- **N'importe quel serveur compatible OpenAI** : Ollama, LM Studio, Mistral…
- **Aucune** : transcription et recherche seulement.

Si le fournisseur refuse la clé ou que le crédit est épuisé, les résumés se mettent en pause
au lieu de faire échouer chaque lien, et reprennent seuls une fois le problème réglé.

## Quand les vidéos sont analysées

Télécharger et transcrire une vidéo occupe le processeur une minute ou plus. Choisis dans
**Réglages → Analyse** : dès qu'un lien arrive, seulement pendant une plage horaire (la nuit,
par lots), ou seulement à la demande. Les résumés (un appel à l'IA) partent toujours tout de
suite.

### Sur un autre ordinateur

N'importe quelle machine avec [uv](https://docs.astral.sh/uv/) et ffmpeg peut prendre la
partie lourde :

```sh
git clone https://github.com/Nakougiko/better-fav && cd better-fav
uv run better-fav-worker --server http://<serveur>:8000 --token <BF_API_TOKEN> --name portable
```

Il télécharge et transcrit les vidéos en attente, renvoie le résultat, et le serveur écrit le
résumé (la clé de l'IA ne quitte jamais le serveur). `--once` s'arrête quand la file est vide.

## Raccourci iPhone

Partage une vidéo TikTok, un Reel ou une vidéo YouTube vers Better Fav depuis la feuille de
partage, avec une notification qui dit si ça a marché.
[Récupère le raccourci](https://www.icloud.com/shortcuts/c4b4243f82914a649f6630be7b6aaec8),
puis indique l'adresse de ton serveur et ta clé dans ses deux premières actions. Guide
complet : [français](docs/ios-shortcut.fr.md) · [English](docs/ios-shortcut.md).

## Assistants IA (MCP)

Better Fav sert le protocole [MCP](https://modelcontextprotocol.io) sur `/mcp`, protégé par la
clé d'API. Outils : `search_favorites`, `browse_favorites` (parcourir tout un thème),
`get_favorite`, `view_images` (voir les images d'une fiche), `similar_favorites`,
`list_themes`, `list_collections`, `recent_favorites` (lecture seule ; les fiches archivées ou à la corbeille sont masquées).
**Réglages → Assistant IA** donne la configuration prête à copier pour chaque application.
Pour Claude Code :

```sh
claude mcp add --transport http better-fav http://<serveur>:8000/mcp --header "Authorization: Bearer <BF_API_TOKEN>"
```

Renseigne `BF_PUBLIC_URL` pour que les réponses renvoient vers les fiches.

## Sources

Tout ce que [yt-dlp](https://github.com/yt-dlp/yt-dlp) prend en charge ; les posts photo
passent par gallery-dl. TikTok marche sans compte. Instagram demande en général un fichier
`cookies.txt` (`BF_COOKIES_FILE`). Les deux téléchargeurs se mettent à jour tout seuls.

## Mot de passe oublié

```sh
docker compose exec -u bf better-fav python -m app.auth reset
```

Les pages sont de nouveau ouvertes : choisis un nouveau mot de passe dans
**Réglages → Accès**.

## Développement

Voir [CONTRIBUTING.md](CONTRIBUTING.md). Les changements sont listés dans
[CHANGELOG.md](CHANGELOG.md).

## Mentions légales

Better Fav sert à archiver **tes propres** vidéos enregistrées, pour un usage personnel, sur
ton propre serveur. Respecte les conditions des plateformes et les droits des créateurs.

## Licence

[AGPL-3.0](LICENSE). Inspiré de [reels-vault](https://github.com/sosoj92/reels-vault).
