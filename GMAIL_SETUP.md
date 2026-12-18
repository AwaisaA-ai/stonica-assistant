# Gmail (OAuth) setup

Stonica talks to Gmail through Google's official API. No Gmail password is stored
anywhere — you sign in once in a browser and a refresh token is saved locally.

This is a one-time setup for a personal Gmail account.

---

## 1. Create a Google Cloud project

1. Open <https://console.cloud.google.com/> and sign in with the Google account
   Stonica should use.
2. Create a project (or select one), for example **Stonica-Local**.

## 2. Enable the Gmail API

1. **APIs & Services → Library**
2. Search **Gmail API** and click **Enable**.

## 3. Configure the consent screen

1. **APIs & Services → OAuth consent screen**
2. User type: **External** → **Create**
3. App name `Stonica`, your support email, your developer email.
4. Add exactly these scopes:
   - `https://www.googleapis.com/auth/gmail.modify`
   - `https://www.googleapis.com/auth/gmail.send`
5. **Test users → Add users** and add your own Gmail address.
   While the app is in Testing, only listed addresses can sign in.
6. Save through the remaining pages.

## 4. Create OAuth credentials

1. **APIs & Services → Credentials → Create credentials → OAuth client ID**
2. Application type: **Desktop app**
3. Name it **Stonica Gmail** → **Create**
4. Click **Download JSON**.

## 5. Install the file

Save the download as:

```
config/gmail_credentials.json
```

next to `api_keys.json`. That is the only manual file step.

## 6. First consent

Start Stonica and ask for your mail, for example:

> "Gmail me unread mails dikhao"

(`gmail status` only checks the files; it does not open the browser.) The first
real Gmail request opens a browser. Sign in, approve the two scopes, and the
token is written to `config/gmail_token.json`. You have about three minutes to
finish the consent page. Later calls refresh the token silently; if the refresh
token was revoked or expired, Stonica opens the browser for a fresh sign-in.

If you prefer not to open the browser from inside the app, run this once in the
project folder:

```bash
python -c "from core import gmail_client; gmail_client._service()"
```

## What you can ask

- "Gmail me unread mails dikhao"
- "Ali ki email search karo"
- "Yeh mail parho" (after a search returns ids)
- "Yeh reply bhej do: ..."
- "Yeh mail mark as read karo"
- "Ek draft banao Ali ko, subject: Invoice"

Sending is explicit: the action sends when you ask it to. Drafts are safer — they
are stored in Gmail and you can review them there.

## Troubleshooting

**`access_denied`** — your address is not in Test users, or you did not approve
both scopes. Fix the consent screen and delete `config/gmail_token.json`, then
retry.

**`gmail_credentials.json is a folder, not a file`** — the download was saved
as a folder (or a folder with that name is in the way). Delete it and save the
JSON file with the same name.

**`invalid_client`** — the downloaded JSON is not an OAuth *Desktop app* client,
or it belongs to a different project. Download it again.

**`insufficientPermissions`** — the token was created before the scopes were
added. Delete `config/gmail_token.json` and retry.

**Still stuck** — remove both `gmail_token.json` and the credentials file, then
repeat from step 4. Nothing else stores Gmail state.

## Privacy

The token lives only in `config/`, which is git-ignored. Stonica only reads the
mail you ask about and only sends what you approved. Revoke access any time at
<https://myaccount.google.com/permissions>.
