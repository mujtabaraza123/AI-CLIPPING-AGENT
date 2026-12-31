# Install for the first time

Everything is free. Already installed? Then see [UPDATE.md](UPDATE.md).

## 1. Install the program (once, 10 to 30 minutes)

Download this file and unzip it into your Documents folder:
<https://github.com/mujtabaraza123/AI-CLIPPING-AGENT/archive/refs/heads/ai-agent-development.zip>

**Windows**

1. Open the unzipped folder and double-click `setup-windows.bat`.
2. If a blue window says "Windows protected your PC", click **More info**, then **Run anyway**.
3. Type `y` when it asks about Urdu.
4. Wait for **SETUP FINISHED**.

**Mac**

1. Open the **Terminal** app. Type `bash` and a space, drag `setup-mac.command` into the window, and press Enter.
2. Type `y` when it asks about Urdu.
3. Wait for **SETUP FINISHED**.

If a line starts with `[PROBLEM]`, do what stands below it and run the setup again.

## 2. Start it

- **Windows:** double-click `start-windows.bat`.
- **Mac:** double-click `start-mac.command`. If the Mac blocks it, open **System Settings > Privacy & Security** and
  click **Open Anyway**.

Your browser opens the dashboard. Keep the black window open while you work. A yellow **DRY RUN** label must be at the
top of the page.

## 3. Make your first clips

1. Take a video **you own**. For a video on your own YouTube channel, download it in
   [YouTube Studio](https://studio.youtube.com): **Content > ⋮ > Download**.
2. In the dashboard, open **Add videos**. Choose that it is your own file, fill in the form, tick the confirmation,
   and click **Save authorization**.
3. Under **2. Add a video**, choose the file and click **Add file**.
4. Wait. A one-hour video takes roughly 10 to 30 minutes.

## 4. Connect YouTube (optional)

1. Open the [Google Cloud console](https://console.cloud.google.com/). Click the project list at the top, then
   **New project**, then **Create**.
2. Search for **YouTube Data API v3** at the top, open it, and click **Enable**.
3. Search for **Google Auth Platform**, open it, click **Get started**, and fill in the form. Choose **External**.
4. Open **Audience > Test users > Add users** and add your own Google address.
5. Open **Clients > Create client**, choose **Desktop app**, click **Create**, then **Download JSON**. Do this at once:
   the file cannot be downloaded later.
6. In the program folder, make a folder named `secrets`, and move the file there. Its name must be
   `youtube_client.json`; if it is not, the dashboard notices and offers **Fix the file name**.
7. In the dashboard, click **Connect YouTube** at the left. Google's page opens; choose your channel and allow
   uploading.

While the app is in "Testing", Google ends this connection after 7 days. The dashboard shows when that has happened and
offers **Reconnect YouTube**.

## 5. Let the program post to Instagram (optional, the hardest step)

Not needed if you post by hand: the dashboard helps with that.

1. In the Instagram app, switch to a **professional account** and link it to a Facebook Page.
2. Follow Meta's guide to
   [create an app](https://developers.facebook.com/documentation/instagram-platform/create-an-instagram-app).
   Choose **API setup with Facebook login**, not "Instagram login".
3. Create a long-lived token with the permission `instagram_content_publish`, and look up your Instagram user ID, as
   described in [Meta's guide](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-facebook-login/business-login-for-instagram).
4. In the `secrets` folder, make a text file named `instagram.env` with these two lines:

```
INSTAGRAM_USER_ID=your number
INSTAGRAM_ACCESS_TOKEN=your token
```

Never send this file, or anything else in `secrets`, to anyone. Do not paste it into a chat.
