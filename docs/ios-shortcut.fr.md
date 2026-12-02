# Raccourci iOS « Envoyer à Better Fav »

*[English version](ios-shortcut.md)*

Le raccourci ajoute ce que tu partages (TikTok, Reel, YouTube…) à ta bibliothèque Better
Fav et affiche une notification avec le résultat. Il ne contient que 6 actions et aucune
condition : c'est le serveur qui trouve le lien dans le texte partagé et qui prépare le
message à afficher.

Prérequis :
- l'adresse de ton serveur Better Fav, par exemple `https://fav.exemple.com` ;
- le jeton API (`BF_API_TOKEN`), visible dans **Réglages** de Better Fav ;
- un iPhone ou un iPad joignable par le serveur : même réseau, VPN ou adresse publique.

## Option rapide : installer le raccourci partagé

1. Sur l'iPhone, ouvre [le raccourci Better Fav](https://www.icloud.com/shortcuts/c4b4243f82914a649f6630be7b6aaec8), puis touche **Obtenir le raccourci**.
2. Dans l'app **Raccourcis**, touche **…** sur le raccourci pour l'ouvrir.
3. Remplace le texte de la 1re action (`https://your-server.example`) par l'adresse de
   ton serveur.
4. Remplace le texte de la 2e action (`YOUR-TOKEN`) par ton jeton.
5. Va directement à [Vérifier](#vérifier).

## Le créer soi-même (5 minutes)

Les libellés ci-dessous sont ceux d'iOS 17 et suivants, en français.

### 1. Créer le raccourci et le mettre dans le menu Partager

1. App **Raccourcis**, onglet **Raccourcis**, bouton **+**.
2. Touche le nom en haut et renomme le raccourci **Envoyer à Better Fav**. Dans ce même
   menu, tu peux choisir une icône (par exemple un signet) et une couleur.
3. Ouvre les détails du raccourci (bouton ⓘ, ou le menu sous le nom selon la version)
   et active **Afficher dans la feuille de partage**.
   Une action **Recevoir … depuis Feuille de partage** apparaît en haut.
4. Dans cette action, touche **Tout** (les types acceptés), puis **Effacer**. Active
   seulement **URL** et **Texte**, puis touche **OK**. Sinon le raccourci apparaît en
   partageant une photo, un contact, etc.
5. Toujours dans cette action, touche **Continuer** (ce qui se passe sans entrée) et choisis
   **Obtenir le presse-papiers**. Le raccourci marche alors aussi depuis un widget ou Siri,
   juste après avoir copié un lien.

### 2. Les deux réglages : adresse et jeton

6. Ajoute une action **Texte**. Tape l'adresse du serveur, par exemple
   `https://fav.exemple.com` (un `/` à la fin ne gêne pas).
7. Touche le résultat de cette action, puis **Renommer**, et appelle-le **Serveur**.
   Sur certaines versions, il faut ajouter à la place une action **Définir la variable**
   nommée `Serveur`.
8. Ajoute une deuxième action **Texte** avec ton jeton, et nomme son résultat **Jeton**.

> Pourquoi deux actions Texte ? Toute la configuration est au même endroit, en haut du
> raccourci : c'est ce qu'on modifie après l'installation, et ce qu'on remplace avant
> de partager.

### 3. L'envoi

9. Ajoute **Obtenir le contenu de l'URL**.
   - URL : insère la variable **Serveur**, puis tape `/api/items` juste derrière
     (résultat : `Serveur/api/items`).
   - Touche **Afficher plus** (ou la flèche) et règle :
     - **Méthode** : `POST`.
     - **En-têtes** : **Ajouter un nouvel en-tête**. Clé `Authorization`, valeur la
       variable **Jeton**. Le mot « Bearer » n'est pas nécessaire, le serveur accepte le
       jeton seul.
     - **Corps de la requête** : `JSON`. **Ajouter un nouveau champ** de type **Texte**,
       clé `url`, valeur la variable **Entrée du raccourci**.
10. Ajoute **Obtenir la valeur du dictionnaire** : *Obtenir* **Valeur** pour la clé
    `message` dans **Contenu de l'URL**.
11. Ajoute **Afficher une notification**, et mets la variable **Valeur du dictionnaire**
    dans le texte. Désactive **Jouer le son** si tu préfères qu'elle soit discrète.

Le raccourci se lit de haut en bas :

```
Recevoir URL et Texte depuis Feuille de partage (sinon : presse-papiers)
Texte  « https://fav.exemple.com »        → Serveur
Texte  « ton-jeton »                       → Jeton
Obtenir le contenu de Serveur/api/items    POST · Authorization: Jeton · JSON {url: Entrée du raccourci}
Obtenir la valeur de « message » dans Contenu de l'URL
Afficher une notification « Valeur du dictionnaire »
```

### 4. Partager le raccourci (facultatif)

Un lien iCloud de raccourci est **public** : n'importe qui peut lire son contenu, donc ton
adresse et ton jeton. Partage toujours une **copie** sans tes valeurs :

12. Sur le raccourci, appui long, puis **Dupliquer**.
13. Dans la copie, remplace :
    - le texte de la 1re action par `https://your-server.example` ;
    - le texte de la 2e action par `YOUR-TOKEN`.
14. Renomme la copie comme l'original, puis partage-la : **Copier le lien iCloud**, puis
    **Copier le lien**. Tu peux ensuite supprimer la copie : le lien reste valable.

> iOS propose aussi des **questions d'importation** (Configuration, **Ajouter une
> nouvelle question**), qui demandent ces valeurs à l'installation. Elles ne
> s'enregistrent pas sur plusieurs versions récentes d'iOS : la copie avec des valeurs
> à remplacer marche partout.

## Vérifier

1. Copie un lien TikTok, puis lance le raccourci depuis l'app Raccourcis.
2. La première fois, iOS demande deux autorisations :
   - **« Envoyer à Better Fav » veut se connecter à …** : réponds **Toujours autoriser** ;
   - les **notifications** pour Raccourcis : **Autoriser**.
3. Une notification **« Ajouté ✓ (1 en attente) »** apparaît. Relancé avec le même lien, le
   raccourci affiche **« Déjà dans Better Fav »**.
4. Ensuite, depuis TikTok : **Partager**, puis **Plus**, puis **Envoyer à Better Fav**. Sur
   Instagram : **Partager**, puis **Partager vers…**. Pour avoir le raccourci en haut de la
   liste, touche **Modifier les actions** au bas du menu Partager et ajoute-le à tes
   favoris.

## Ce que dit la notification

| Notification | Signification | Que faire |
|---|---|---|
| Ajouté ✓ (N en attente) | La vidéo est dans la file. Elle sera analysée selon le mode choisi dans les Réglages. | Rien |
| Déjà dans Better Fav | Ce lien (ou la même vidéo sous un autre lien) est déjà enregistré. | Rien |
| Échec : Jeton refusé… | Le jeton de l'action **Jeton** ne correspond pas à celui du serveur. | Recopie-le depuis les Réglages, sans espace autour. |
| Échec : Ce site n'est pas pris en charge (…) | Le lien vient d'un site que Better Fav ne sait pas traiter (une page web, un lien iCloud…). Rien n'a été ajouté. | Partage une vidéo ou un post (TikTok, Instagram, YouTube, X…). |
| Échec : Aucun lien trouvé… | Ce qui a été partagé ne contient pas de lien. | Partage la vidéo elle-même, pas une capture. |
| Échec : requête invalide… | Le corps n'est pas du JSON avec un champ `url`. | Vérifie l'étape 9 : Corps = JSON, clé `url` en minuscules. |
| Alerte iOS « Impossible de se connecter au serveur » (pas de notification) | Le serveur est injoignable : mauvaise adresse, hors du réseau, VPN coupé. | Ouvre l'adresse du serveur dans Safari pour vérifier. |
