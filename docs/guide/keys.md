# Free keys

[Guide contents](README.md)

A key is like a password that lets the app ask a service for data. There are two, and **both are optional.**
You make each account yourself on the provider's own website, and its rules apply. Provider pages were checked on
23 December 2026 and can change.

**Never show a key to anyone.** Do not paste it into a chat, an issue or a screenshot.

## Add or remove a key

1. In A.G.I.C.I., open **Setup** and find the connection.
2. Paste the key and press **Save**.
3. Press **Restart now** at the top of the page. The key is used after that restart, which takes a few seconds.
4. Later you can press **Replace** or **Remove** on the same connection, and restart again.

The app never shows a saved key again.

## Currency pairs (Tiingo)

Data from [Tiingo](https://www.tiingo.com). Not yet tried with a real token. It gives you [currency charts](charts.md),
and nothing more: wallets, AI traders and the assistant do not get these prices. The app does not save them, because
Tiingo's free plan does not allow it ([terms](https://app.tiingo.com/tos/), section 1.6).

1. Open <https://www.tiingo.com> and create a free account. Confirm your email if asked.
2. Sign in and open the API token page from your account menu, or from "Click here to see your API Token" on
   <https://www.tiingo.com/documentation/general/connecting>.
3. Copy the token, paste it into **Setup**, press **Save**, then **Restart now**.

The free plan is for your own personal use only: you may not show or share the data with others
([source](https://www.tiingo.com/about/pricing)). Tiingo's documentation says the free plan includes live currency
prices ([source](https://www.tiingo.com/documentation/websockets/forex)).

## Research assistant (NVIDIA)

Not yet tried with a real key. Your question and the data the assistant uses are sent to NVIDIA. See
[privacy](../../PRIVACY.md).

1. Open <https://build.nvidia.com> and sign in or create a free account.
2. Open any model page and click **Get API Key**
   ([source](https://docs.api.nvidia.com/nim/docs/api-quickstart)).
3. Copy the key, paste it into **Setup**, press **Save**, then **Restart now**.

The free service is a trial with limits that NVIDIA sets and can change.

Next: [Backup, update, remove](backup-update-remove.md)
