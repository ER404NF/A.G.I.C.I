# How to publish A.G.I.C.I.

A checklist for the owner. No programming needed. Every step costs **0**. If a page ever asks you for a card or money,
stop: something is wrong.

**Step 7 is required, even if you are in a hurry.** The only prices in 0.1.0 are currency charts from Tiingo, and no real
Tiingo token has ever been tried. You must see a currency chart work before you publish.

Do steps 1 to 9 in order. Steps 10 to 13 are optional, for later. The outside pages were checked on 23 December 2026.
Menus can move a little.

Your project page is <https://github.com/ER404NF/A.G.I.C.I>. Sign in as ER404NF.

## 1. Protect your GitHub account

Whoever gets into this account can give every user a bad file. So do this first.

1. Open <https://github.com/settings/security>.
2. Under **Two-factor authentication**, click **Enable two-factor authentication**.
3. Scan the picture with an authenticator app on your phone, for example Google Authenticator or Microsoft
   Authenticator. Type the 6-digit code it shows.
4. Click **Download** to save the recovery codes. Keep them somewhere other than your phone.
5. Click **I have saved my recovery codes**.

**It worked if** the page says two-factor authentication is on. Ask violettflynn to do the same.
([GitHub's instructions](https://docs.github.com/en/authentication/securing-your-account-with-two-factor-authentication-2fa/configuring-two-factor-authentication))

## 2. Clean up two old privacy leaks

**An old password.** A local database password and an old settings file were saved in the project's public history.
Deleting files does not remove them from the history. We looked at the settings file: it held no key for any service.

If you ever used that database password anywhere else, change it there. This project no longer uses it: we compared it
with both of today's local passwords, and it matches neither. New installs of the app are not affected.

**Email addresses.** Each saved change carries its author's email address. Some old ones show a personal address. To
stop that for new ones:

1. Open <https://github.com/settings/emails>.
2. Switch on **Keep my email addresses private** and **Block command line pushes that expose my email**.
3. Ask Claude: "Use my GitHub no-reply address for commits in this project."

Ask violettflynn to do the same. Old changes keep the old address. Removing it means rewriting the whole history,
which we do not advise just before a release.

**It worked if** both switches are on and nothing you use is protected by the old password.

## 3. GitHub settings

### Website source

1. Open <https://github.com/ER404NF/A.G.I.C.I/settings/pages>.
2. Under **Build and deployment**, set **Source** to **GitHub Actions**. It saves by itself.

**It worked if** the box still says "GitHub Actions" after you reload the page.
([Instructions](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site))

### Private security reports

1. Open <https://github.com/ER404NF/A.G.I.C.I/settings/security_analysis>.
   If it does not open: **Settings**, then **Advanced Security** in the side menu.
2. Next to **Private vulnerability reporting**, click **Enable**.

**It worked if** the button now says **Disable**.
([Instructions](https://docs.github.com/en/code-security/security-advisories/working-with-repository-security-advisories/configuring-private-vulnerability-reporting-for-a-repository))

### Description and topics

1. Open the project page. Next to **About** on the right, click the gear.
2. **Description:** `Charts and virtual wallets on your own Windows computer. Indicators, drawing tools, news,
   local AI setup. Free, open source, no tracking. Beta.`
3. **Website:** `https://er404nf.github.io/A.G.I.C.I/`
4. **Topics:** type each one and press Enter: `paper-trading`, `charting`,
   `windows`, `desktop-app`, `fastapi`, `react`, `ollama`
5. Click **Save changes**.

**It worked if** the text shows on the right of the project page.

### A place to talk (optional)

Open <https://github.com/ER404NF/A.G.I.C.I/settings>, scroll to **Features** and click **Set up discussions**.
([Instructions](https://docs.github.com/en/discussions/quickstart))

## 4. Bring the work into `main`

The new work is on your computer, not yet on GitHub. `main` is the public version.

1. Ask Claude: "Check that no secret or private detail is in my uncommitted work. Then commit it, push the branch and
   open a pull request to main."
2. Open the link Claude gives you. It ends in `/pull/` and a number.
3. Wait until the checks at the bottom are green. If one is red, copy its name to Claude and ask for a fix.
4. Click **Merge pull request**, then **Confirm merge**.

**It worked if** the page says "Merged" in purple.

Leave the many small "Bump ..." pull requests for later. Do not merge them just before a release.

## 5. Check the website

1. Open <https://github.com/ER404NF/A.G.I.C.I/actions> and click **Website** on the left. Wait for a green tick. If
   there is no run, click **Run workflow** and the green button.
2. Open <https://er404nf.github.io/A.G.I.C.I/>.

**It worked if** you see the home page. The download button leads to an empty releases page until step 9. So do not
share the address yet.

## 6. Trial build

1. Open <https://github.com/ER404NF/A.G.I.C.I/actions> and click **Release** on the left.
2. Click **Run workflow**. Leave **Make a draft release** off. Click the green **Run workflow** button.
3. Wait for the green tick. If it is red, click the run, copy the last red lines to Claude.
4. Click the finished run. At the bottom, under **Artifacts**, click **installer** to download it.

**It worked if** you get a zip file with `AGICI-Setup-0.1.0.exe` inside. Nothing is public yet.

## 7. Try it like a stranger

Use another Windows computer or another Windows user account if you can. It should not have your developer files.

1. Unzip the file and run the installer. Expect the blue Windows warning: **More info**, **Run anyway**.
2. Follow the [user guide](../guide/first-run.md) and tick these off:
   - [ ] It opens, and you can create a sign-in
   - [ ] Searching for `EUR` finds currency pairs
   - [ ] You can make a wallet and set limits
   - [ ] **News** shows headlines after about half an hour
   - [ ] **Reset A.G.I.C.I. password** in the Start menu works, and your wallet is still there
   - [ ] After closing and starting again, everything is still there
   - [ ] Uninstall asks about your data and works
3. **Required: the currency chart test.** Do it before you uninstall, and on a weekday, because the currency market is
   closed at the weekend. It is also closed or very quiet on 25 December and 1 January.
   1. Make a free Tiingo account and copy your token: [the steps](../guide/keys.md#currency-pairs-tiingo). It costs 0.
      If it asks for a card, stop. Paste the token only into the app, never into a chat.
   2. In the app, open **Setup**, find the Tiingo connection, paste the token and press **Save**.
   3. Press **Restart now** and wait until the app is back.
   4. Search for `EUR/USD` and open it. Try **1m**, **1h** and **1D**.
   - [ ] Each one shows candles
   - [ ] On **1m**, the newest candle moves within a minute or two
   - [ ] The page says "Data sourced by Tiingo"

**If the currency chart test fails, do not publish.** Tell Claude what you saw, without the token. If it works, ask Claude
to remove "not tried with a real token" from the texts, then start again at step 4.

**It worked if** every box is ticked. If not, tell Claude what happened, and start again at step 4 with the fix.

## 8. Make the draft release

1. Open <https://github.com/ER404NF/A.G.I.C.I/actions>, click **Release** on the left, then **Run workflow**.
2. Make sure the branch is `main`. This time **tick Make a draft release**. Click the green button.
3. Wait for the green tick. Then open <https://github.com/ER404NF/A.G.I.C.I/releases>.

You do not have to set a date. The release text gets the day of this run by itself.

**It worked if** you see "A.G.I.C.I. 0.1.0 (beta)" with the word **Draft**. Only people with access to the project can
see it.

Check the draft:

- [ ] It has two files: `AGICI-Setup-0.1.0.exe` and `SHA256SUMS.txt`
- [ ] The text matches the [changelog](../../CHANGELOG.md), with a date instead of "Unreleased"
- [ ] Download both, and [check the code](../guide/install.md#check-the-file) as a user would
- [ ] Install this exact file once more and open the `EUR/USD` chart

## 9. Publish

1. On the draft, click the pencil.
2. **This is a pre-release** must stay **off**. Otherwise the website's download button does not find it.
3. Click **Publish release**.

**It worked if** <https://github.com/ER404NF/A.G.I.C.I/releases/latest> opens your release in a private browser window,
where you are not signed in.

A new **Release** run may start by itself now. It stops early and changes nothing.

Then ask Claude: "0.1.0 is published. Put its date in CHANGELOG.md in the next change."

After that you can post the short note for GitHub Discussions. Keep the wider [announcements](ANNOUNCEMENTS.md) until
wallets can trade. For the first days, look at
<https://github.com/ER404NF/A.G.I.C.I/issues> daily.

**If something is badly wrong:** open the release, click the pencil, tick **This is a pre-release**, and save. The
download button then no longer offers it. Fix it and publish 0.1.1. Do not replace the file inside a published release,
because its check code would no longer match.

---

# Later, in order of value

| Extra | Cost | Worth it now? |
|---|---|---|
| SignPath signing | 0 | **Apply after the first release** |
| winget | 0 | **After signing**, or after a few quiet weeks |
| Microsoft Store | 0 | **No, not now** |
| Letters to data providers | 0 | **Optional.** Tiingo first |

## 10. SignPath Foundation: a free signature

**What you get:** the installer carries a real signature, so Windows names a publisher and Smart App Control can allow
it. The name shown is "SignPath Foundation", not yours. New files may still get a warning until enough people have used
them.

**What they ask** ([terms](https://signpath.org/terms.html)):

- An approved open source licence for everything, with no closed parts of your own. We use Apache 2.0.
- The program is **already released** and is maintained. So this comes after step 9.
- Two-factor sign-in for everyone in the team. That is step 1.
- A page called "Code signing policy" that names the team and links the privacy page. Ask Claude to add it when you
  apply.
- You approve each release by hand.
- They judge the project's reputation. The page does not say how, and a new project may be told to wait.

**How:** open <https://signpath.org/apply> and fill in the form yourself. When they say yes, ask Claude to add signing to
the Release workflow.

**It worked if** you get an acceptance email. We could not see the form's questions or how long an answer takes.

## 11. winget: install by command

**What you get:** people can type `winget install` and the app's name. It suits technical users.

**What it asks**
([steps](https://learn.microsoft.com/en-us/windows/package-manager/package/repository),
[rules](https://learn.microsoft.com/en-us/windows/package-manager/package/windows-package-manager-policies)): the
installer comes from our own release page, works without questions, uninstalls cleanly, and passes several virus
scanners. The rules do not list a signature as a must, but unsigned files are more likely to be stopped by a scanner.
A person at Microsoft also reviews it.

**How:**

1. Open the Start menu, type `terminal`, press Enter.
2. Type `winget install wingetcreate` and press Enter.
3. Type `wingetcreate new` followed by a space and the address of the installer. To get the address, right-click
   `AGICI-Setup-0.1.0.exe` on the release page and choose **Copy link**.
4. Answer the questions. Use `ER404NF.AGICI` as the package identifier. At the end say yes to submitting. Your browser
   opens so you can sign in to GitHub.

**It worked if** a pull request with your app's name appears at <https://github.com/microsoft/winget-pkgs/pulls>, and later
says "Merged". You repeat this for each version with `wingetcreate update`.

## 12. Microsoft Store: not now

It is free. An individual can register for 0 at <https://storedeveloper.microsoft.com>, but Microsoft asks for a
government ID and a selfie
([source](https://learn.microsoft.com/en-us/windows/apps/publish/whats-new-individual-developer)). The reasons to wait
come from the [Store policies, version 7.20](https://learn.microsoft.com/en-us/windows/apps/publish/store-policies), in
force since 22 October 2026:

- **Signing (10.2.9).** An EXE installer and every program file inside it must be signed with a trusted certificate.
  Ours is not. The other way is to rebuild the app as an MSIX package, which Microsoft signs for free
  ([source](https://learn.microsoft.com/en-us/windows/apps/publish/publish-your-app/msi/app-package-requirements)).
  That is real work, because the app contains its own database.
- **Account type (10.8.3 and 10.14).** Individual accounts are fine for one developer, but not if the app *requires*
  financial information for its main function. Microsoft counts "API secret keys" and "access to cryptocurrency
  exchanges" as financial information. Our keys are optional, and all money is virtual. So
  an individual account **may** be allowed. **We could not confirm this:** only Microsoft can say. If they disagree, a
  company account is needed, and that means a registered business.
- **AI answers (11.16).** The Store page must say that the app uses live AI, and users need a way to report bad
  answers to you.
- **Privacy page (10.5.1).** Needed. We have one.

**Before you spend time on it**, ask Microsoft's developer support after you register (look for **Support** or **Help** in
Partner Center; we could not open that page without an account): "My free app simulates trading with
virtual money. It can optionally use the user's own market-data token. It cannot trade real money. May I publish it
from an individual account under 10.8.3 and 10.14?"

## 13. Letters to data providers (optional)

Each letter asks a company for something the app cannot do today. Fill in the name,
send the letter from your own mailbox, and show Claude the answer before anything changes. **No answer means no.**

| Order | Letter | What a yes could unlock |
|---|---|---|
| 1 | [Tiingo](TIINGO-DEVELOPER-EMAIL.md) | Practice trades with currency pairs in wallets. AI traders would still need to be built |
| 2 | [Coinbase](COINBASE-PERMISSION-REQUEST.md) | Crypto prices without a key, for charts and wallets |
| 3 | [Alpaca](ALPACA-NOTICE.md) | US stock prices, for users who enter their own free key |

Other crypto exchanges you could ask, with no letter prepared: Bitstamp (`partners@bitstamp.net`) and Kraken
(`marketdata@kraken.com`).

**It worked if** you get a clear written answer that covers this app and its users.

## Not worth doing

- **Buying a signing certificate.** It costs money every year.
- **Paid advertising.** Not for a beta.
- **Hosting the app online for others.** The free data plans are for each person's own use, and you would become
  responsible for other people's accounts.
