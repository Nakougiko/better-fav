# iOS Shortcut "Send to Better Fav"

*[Version française](ios-shortcut.fr.md)*

The shortcut adds whatever you share (TikTok, Reel, YouTube…) to your Better Fav library
and shows a notification with the result. It has 6 actions and no conditions: the server
finds the link in the shared text and prepares the message to display.

You need:
- your Better Fav server address, e.g. `https://fav.example.com`;
- the API token (`BF_API_TOKEN`), shown in Better Fav **Settings**;
- an iPhone or iPad that can reach the server (same network, VPN or public address).

## Quick option: install the shared shortcut

1. On the iPhone, open [the Better Fav shortcut](https://www.icloud.com/shortcuts/c4b4243f82914a649f6630be7b6aaec8) and tap **Get Shortcut**.
2. In the **Shortcuts** app, tap **…** on the shortcut to open it.
3. Replace the text of the 1st action (`https://your-server.example`) with your server
   address.
4. Replace the text of the 2nd action (`YOUR-TOKEN`) with your token.
5. Go to [Check](#check).

## Build it yourself (5 minutes)

Labels are those of iOS 17 and later.

### 1. Create it and put it in the Share Sheet

1. **Shortcuts** app, **Shortcuts** tab, **+**.
2. Tap the name at the top and rename it **Send to Better Fav**. In the same menu you can
   pick an icon (e.g. a bookmark) and a color.
3. Open the shortcut details (ⓘ, or the menu under the name depending on the version) and
   turn on **Show in Share Sheet**. A **Receive … from Share Sheet** action appears at
   the top.
4. In that action, tap **Any** (the accepted types), then **Clear**. Turn on only **URLs**
   and **Text**, then tap **Done**. Otherwise the shortcut shows up when sharing a photo,
   a contact, etc.
5. In the same action, tap **Continue** (what happens with no input) and choose
   **Get Clipboard**. The shortcut then also works from a widget or Siri, right after
   copying a link.

### 2. The two settings: address and token

6. Add a **Text** action with the server address, e.g. `https://fav.example.com`
   (a trailing `/` is fine).
7. Tap this action's output, then **Rename**, and call it **Server**. On some versions,
   add a **Set Variable** action named `Server` instead.
8. Add a second **Text** action with your token and name its output **Token**.

> Why two Text actions? All the configuration sits in one place at the top of the shortcut:
> that's what you edit after installing, and what you replace before sharing.

### 3. The request

9. Add **Get Contents of URL**.
   - URL: insert the **Server** variable, then type `/api/items` right after it
     (result: `Server/api/items`).
   - Tap **Show More** (or the arrow) and set:
     - **Method**: `POST`.
     - **Headers**: **Add new header**. Key `Authorization`, value the **Token** variable.
       No need for "Bearer": the server accepts the bare token.
     - **Request Body**: `JSON`. **Add new field** of type **Text**, key `url`, value the
       **Shortcut Input** variable.
10. Add **Get Dictionary Value**: get **Value** for key `message` in
    **Contents of URL**.
11. Add **Show Notification** and put the **Dictionary Value** variable in its text. Turn
    off **Play Sound** if you want it quiet.

Read top to bottom:

```
Receive URLs and Text from Share Sheet (no input: Get Clipboard)
Text  "https://fav.example.com"            → Server
Text  "your-token"                          → Token
Get Contents of Server/api/items            POST · Authorization: Token · JSON {url: Shortcut Input}
Get Value for "message" in Contents of URL
Show Notification "Dictionary Value"
```

### 4. Share the shortcut (optional)

A shortcut's iCloud link is **public**: anyone can read its content, including your
address and token. Always share a **copy** without your values:

12. Long-press the shortcut, then **Duplicate**.
13. In the copy, replace:
    - the 1st action's text with `https://your-server.example`;
    - the 2nd action's text with `YOUR-TOKEN`.
14. Give the copy the original name, then share it: **Copy iCloud Link**, then
    **Copy Link**. You can delete the copy afterwards: the link stays valid.

> iOS also offers **import questions** (Setup, **Add New Question**) that ask for these
> values on install. They don't save on several recent iOS versions: a copy with values
> to replace works everywhere.

## Check

1. Copy a TikTok link, then run the shortcut from the Shortcuts app.
2. The first time, iOS asks for two permissions:
   - **"Send to Better Fav" would like to connect to …**: answer **Always Allow**;
   - **notifications** for Shortcuts: **Allow**.
3. A notification **"Ajouté ✓ (1 en attente)"** ("added, 1 waiting") appears. Run it
   again with the same link and you get **"Déjà dans Better Fav"** ("already saved").
4. Then, from TikTok: **Share**, then **More**, then **Send to Better Fav**. On other
   apps, use their share button and the system share sheet. To keep the shortcut at the
   top, tap **Edit Actions** at the bottom of the share sheet and add it to your
   favorites.

## What the notification means

| Notification | Meaning | What to do |
|---|---|---|
| Ajouté ✓ (N en attente) | The video is queued. It will be processed according to the mode chosen in Settings. | Nothing |
| Déjà dans Better Fav | This link (or the same video under another link) is already saved. | Nothing |
| Échec : Jeton refusé… | The token in the **Token** action doesn't match the server's. | Copy it again from Settings, with no spaces around it. |
| Échec : Ce site n'est pas pris en charge (…) | The link is from a site Better Fav can't process (a web page, an iCloud link…). Nothing was added. | Share a video or a post (TikTok, Instagram, YouTube, X…). |
| Échec : Aucun lien trouvé… | What was shared contains no link. | Share the video itself, not a screenshot. |
| Échec : requête invalide… | The body is not JSON with a `url` field. | Check step 9: Request Body = JSON, key `url` in lowercase. |
| iOS alert "Could not connect to the server" (no notification) | The server can't be reached: wrong address, off the network, VPN off. | Open the server address in Safari to check. |
