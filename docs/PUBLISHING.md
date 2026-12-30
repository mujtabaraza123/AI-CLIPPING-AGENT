# Publishing

Nothing is posted until you do all of this yourself:

1. connect the account,
2. set `mode = "live"` under `[publishing]` in `config.toml`,
3. approve each clip for each platform.

Try it with the default `mode = "dry_run"` first. Approving a clip then writes what would be posted to
`data/dry_run/`. Those rehearsal approvals never turn into real posts.

Never share or commit the files in `secrets/`. Git ignores the folder. The program never asks for a password.

## YouTube Shorts

The YouTube Data API is free within a daily quota.

1. In the [Google Cloud console](https://console.cloud.google.com/), create a project and enable
   **YouTube Data API v3**. No billing account is needed.
2. Open **Google Auth Platform**, complete **Get started**, and add your own Google account under **Audience >
   Test users**.
3. Under **Clients**, create a client of type **Desktop app**. Download its JSON file at once (it cannot be downloaded
   later) and save it as
   `secrets/youtube_client.json`.
4. Connect. Google's own page opens in your browser:

```bash
clipagent connect youtube
```

The program may only upload. It cannot read, change or delete videos.

- Uploads are private unless you choose otherwise.
- While the consent screen is in "Testing", Google ends the connection after 7 days. Connect again, or publish the app.
- Uploads through your own Google project can be public. (Until 2026, Google locked uploads from unaudited projects
  to private. Its current API description says this no longer applies.)
- To disconnect, delete `secrets/youtube_token.json` and remove access in your
  [Google account](https://myaccount.google.com/permissions).

## Instagram Reels

The content publishing API is free. It needs a professional (Business or Creator) Instagram account.

1. Follow Meta's [content publishing guide](https://developers.facebook.com/docs/instagram-platform/content-publishing/)
   to create an app and a long-lived access token with permission to publish content.
2. Create `secrets/instagram.env`:

```
INSTAGRAM_USER_ID=your numeric Instagram user ID
INSTAGRAM_ACCESS_TOKEN=your token
```

3. Check it. This only looks for the two values and does not contact Instagram:

```bash
clipagent connect instagram
```

- Reels are always public. The API has no private option.
- Tokens expire, usually after about 60 days. Then create a new one.
- Meta retires old API versions; v24.0 is listed until February 2028. If requests fail for that
  reason, raise `instagram_api_version`.
- Choose "Instagram API with **Facebook Login**". Meta allows direct file uploads only with it, not with
  "Instagram Login".

## When something goes wrong

| Status | Meaning |
|---|---|
| `uploading` | In progress, or waiting to resume. It continues by itself. |
| `failed` | Not posted. Read the error, then approve the clip again. |
| `needs_review` | The platform cannot say whether the post went online. Look, then answer in the dashboard. |

Posts wait when the daily limit (`max_per_day`) or the pause between posts (`min_gap_minutes`) applies.
