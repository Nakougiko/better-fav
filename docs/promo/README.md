# Vidéo de présentation

`promo.html` est une animation verticale de 1080×1920 qui dure 27 s et tourne en boucle. Un clic ou la touche Espace la met en pause.

Chaque image est calculée à partir du temps, ce qui permet de l'exporter proprement :

1. Ouvrir `promo.html?record` dans un navigateur piloté (Playwright, par exemple), dans une fenêtre de 1080×1920.
2. Pour i de 0 à 809, appeler `window.seek(i / 30)`, puis faire une capture d'écran nommée `f0000.jpg`, `f0001.jpg`…
3. Assembler les captures en vidéo :
   ```
   ffmpeg -framerate 30 -i f%04d.jpg -c:v libx264 -crf 18 -pix_fmt yuv420p -movflags +faststart better-fav-promo.mp4
   ```

Les comptes et les titres affichés sont inventés.
