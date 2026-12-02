# Vidéo de présentation

Une vidéo verticale de 30 s (1080×1920, 30 i/s), en français, faite avec [HyperFrames](https://github.com/heygen-com/hyperframes) : du HTML animé avec GSAP, rendu image par image en MP4.

- `index.html` : la composition principale. Elle enchaîne les sept scènes et porte la musique et les effets sonores.
- `compositions/` : une scène par fichier : le tas, oubliées, le partage, la fiche, la recherche, « À ressortir » et la fin.
- `assets/` : la police, la musique et les effets sonores.

Les comptes, les titres et les recettes qu'on voit dans la vidéo sont inventés.

## Voir et rendre

Il faut Node.js 22.19 ou plus récent, et FFmpeg.

```bash
cd docs/promo
export HYPERFRAMES_NO_TELEMETRY=1   # optionnel : coupe les statistiques d'usage de l'outil
npx hyperframes@0.10.10 preview     # aperçu modifiable dans le navigateur
npx hyperframes@0.10.10 check       # vérifie la mise en page, la lisibilité et le son
npx hyperframes@0.10.10 render --quality delivery -o better-fav-promo.mp4
```

La vidéo rendue n'est pas versionnée.

## Crédits

- Musique : « Happy Beats / Business Moves vol. 12 », de Sascha Ende ([ende.app](https://ende.app/en)), sous licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Le crédit doit accompagner la vidéo quand on la publie.
- Effets sonores : [Kenney](https://kenney.nl/), domaine public (CC0).
- Police : Instrument Sans, sous licence [SIL Open Font License 1.1](https://openfontlicense.org/).
