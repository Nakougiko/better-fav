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

1. Open the shortcut's iCloud link on the iPhone, tap **Get Shortcut**.
2. Answer the two questions: the server address, then the token.
3. Go to [Check](#check).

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

> Why two Text actions? They are the most reliable fields for **import questions**
> (step 13). When you share the shortcut, the address and the token are not part of it:
> iOS asks the person installing it for theirs.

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

### 4. Prepare it for sharing (optional)

Only if you want to give the shortcut to others. Yours keeps its values.

12. Open the shortcut, tap the settings icon, then **Setup** at the top.
13. **Add New Question**, then tap the field of the first Text action.
    - Question text: `Address of your Better Fav server`
    - Default answer: `https://`
14. Add a second question on the second Text action: `Your Better Fav token (Better Fav
    Settings)`.
15. Tap **Done**, then share the shortcut and choose **Copy iCloud Link**.

> A shortcut's iCloud link is public: anyone can read its content. With import questions,
> the address and the token are **not** included in the share. Without them they would
> be. So never share a shortcut that contains your token without questions.
>
> On iOS 18.5, some users report that import questions don't save. Check by reopening
> **Setup** after tapping **Done**.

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
| Échec : Aucun lien trouvé… | What was shared contains no link. | Share the video itself, not a screenshot. |
| Échec : requête invalide… | The body is not JSON with a `url` field. | Check step 9: Request Body = JSON, key `url` in lowercase. |
| iOS alert "Could not connect to the server" (no notification) | The server can't be reached: wrong address, off the network, VPN off. | Open the server address in Safari to check. |
