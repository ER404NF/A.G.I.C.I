# Wallets

[Guide contents](README.md)

A wallet holds virtual money in US dollars. Nothing is sent to a broker.

**Practice orders are not in this version.** You can make a wallet and set its limits, but not buy or sell in it. There is no
price source that wallets may use yet.

## Make one

1. Open **Wallets**.
2. Give it a name and a starting amount, and click **Create wallet**.
3. Set its risk limits and click **Save limits**. They are kept for when practice orders come:
   - **Leverage** (1 to 500). 1 means no leverage. Higher leverage makes losses grow faster.
   - **Largest order** in dollars.
   - **Daily loss limit** in dollars. When it is reached, new orders will be refused.

![The Wallets page with two virtual wallets, their risk limits, and the notice that practice orders are not in this version](../../site/assets/screenshots/wallets.png)

*Sample data.*

## Change or put away a wallet

- The pencil renames a wallet, and the arrows change the order of the tabs.
- **Archive wallet** puts it away. Nothing is deleted.

Next: [Local AI and AI traders](ai.md)
