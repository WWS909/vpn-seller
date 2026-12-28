<div align="center">

[Русский](README.md) · **English**　|　[Install](#install) · [Gallery](docs/gallery.en.md) · [Themes](#store-design) · [Guide](docs/guide.en.md)

</div>

<p align="center">
<a href="docs/gallery/cover-en.png"><img src="docs/gallery/cover-en.png" alt="VPN Seller · Telegram store and owner dashboard"></a>
</p>

# VPN Seller

**Run a VPN subscription store in your own Telegram bot.** Customers compare plans, pay and set up their devices. Open the same order in the dashboard to check delivery, reply to a support request or see how busy a server is.

Host the application and database on your server. Connect **VPN Seller Node**, **3x-ui**, **Marzban** and **Remnawave** in any combination. Each customer receives a single subscription link covering the locations available to them.

<div align="center">

[Version 1.5.0](CHANGELOG.en.md)　·　[Tests](https://github.com/WWS909/vpn-seller/actions/workflows/tests.yml)　·　[Download ZIP](https://github.com/WWS909/vpn-seller/archive/refs/heads/main.zip)　·　[MIT licence](LICENSE)

</div>

## Gallery

<p align="center">
<a href="docs/gallery/home-en.png"><img src="docs/gallery/home-en.png" width="32%" alt="Subscription and shortcuts"></a>
<a href="docs/gallery/locs-en.png"><img src="docs/gallery/locs-en.png" width="32%" alt="Map and favourite locations"></a>
<a href="docs/gallery/sub-en.png"><img src="docs/gallery/sub-en.png" width="32%" alt="Plan and term"></a>
</p>

<p align="center"><em>Time remaining　·　Location map　·　Subscription options</em></p>

[Browse all 54 screens](docs/gallery.en.md) · [Explore the dashboard](#owner-dashboard) · [Get sample themes](#store-design)

These screenshots use a demo store with fictional accounts, conversations and payments. Select any image to see it at full size.

| Goal | Where to start |
| --- | --- |
| Launch a store | [Install](#install) · [Connect servers](#servers-and-network) · [Import customers](#customer-import) |
| Set up sales | [Mini App](#customer-experience) · [Plans and payments](#plans-and-payments) · [Loyalty](#loyalty-and-discounts) |
| Run daily operations | [Dashboard](#owner-dashboard) · [Customers](#customer-profile) · [Support](#support-and-staff) · [Bot commands](#telegram-commands) |
| Reach customers | [Analytics and campaigns](#analytics-and-campaigns) · [Referrals](#referrals-and-payouts) · [Branding](#store-design) |
| Maintain the service | [Monitoring](#servers-and-network) · [Recovery](#maintenance) · [Development](#development) |

## Install

Start with a fresh **Ubuntu or Debian** server and a bot token from [@BotFather](https://t.me/BotFather). Try a temporary Cloudflare address for evaluation. Use your own domain for a permanent store. You can connect VPN servers later.

If Git is installed, run the following commands on the server.

```bash
git clone https://github.com/WWS909/vpn-seller.git
cd vpn-seller
sudo bash install.sh --en
```

You can also [download the ZIP](https://github.com/WWS909/vpn-seller/archive/refs/heads/main.zip), extract it and run `sudo bash install.sh --en` in the project directory.

1. **Answer six questions.** Enter the bot token, owner Telegram ID, address, dashboard password, currency and database. Choose SQLite or PostgreSQL.
2. **Send `/admin` to the bot.** The Launch checklist shows what remains to be done. A new store starts with no published plans or documents.
3. **Connect and test a server.** Create a plan, enable a payment method, add your contact details and review the store documents.
4. **Try the customer journey.** Use a separate account to check the price, payment, delivery and subscription import. Confirm the connection in the VPN client.

<details>
<summary><strong>Launch checklist and other installation options</strong></summary>

<p align="center">
<a href="docs/gallery/admin-setup-en.png"><img src="docs/gallery/admin-setup-en.png" alt="Launch checklist"></a>
</p>

The installer sets up Docker, the environment file, HTTPS, the bot webhook and the button that opens the store. If ports 80 or 443 are already in use, check the [guide for Caddy, nginx and other proxies](docs/guide.en.md#quick-start).

[Manual installation](docs/guide.en.md#quick-start) · [Without Docker](docs/guide.en.md#without-docker) · [Database options](docs/guide.en.md#database-sqlite-or-postgresql)

</details>

> **Upgrading from the earlier 1.17.x series?** Version 1.0.0 starts a new Git history. Automatic updates will skip the lower version number. Back up the old installation and test recovery separately before moving a live store.

## Customer experience

Customers choose a plan in Telegram, then open their preferred VPN app to connect. The interface supports English and Russian, light and dark modes. You choose which VPN apps to recommend and in what order.

<p align="center">
<a href="docs/gallery/compare-en.png"><img src="docs/gallery/compare-en.png" width="32%" alt="Cost per day"></a>
<a href="docs/gallery/connect-en.png"><img src="docs/gallery/connect-en.png" width="32%" alt="Android setup"></a>
<a href="docs/gallery/devs-en.png"><img src="docs/gallery/devs-en.png" width="32%" alt="Devices and available slots"></a>
</p>

<p align="center"><em>Cost per day　·　Android setup　·　Device management</em></p>

- **Notifications.** The bell shows renewal, data and open invoice reminders. See up to 30 events from the past 30 days, including the latest support reply, purchases, referral rewards and withdrawal decisions. Unread status is specific to this account and device.
- **Data usage.** Check remaining data and overages for the main and separate allowances. The daily calculator estimates how long the balance will last at a chosen rate. Refresh counters if data is incomplete.
- **Daily usage.** Choose 7 or 30 days. Tap a bar to inspect the locations for that date or choose **Peak**. The chart combines recorded usage from all packs by server day. Missing readings appear as gaps.
- **Choose a plan.** See duration, allowances, daily price, discounts and the new expiry date. If terms change during checkout, the customer must confirm the revised offer.
- **Connect.** Choose a device for instructions, one-tap import, a link or a QR code. There is a separate TV tab. Supported apps include Happ, v2RayTun, Incy, OneXray, Karing and Hiddify. Availability depends on the platform and device ID policy.
- **Check import.** The store records when a client fetches its settings. Use the VPN app to check the connection itself.
- **Find a location.** Search countries, save favourites on the device and filter by load. Refresh the subscription to pick up newly added locations.
- **Manage devices.** See free slots, filter by connection state, search and sort longer lists. The shop returns up to 20 unlinked devices. After a lost reply you can check the result without sending the command again. Device limits require an app that sends an HWID. You can rename devices and replace a lost subscription link.
- **Compare plans.** Choose how many devices you need and sort by daily rate, total or term. The comparison includes automatic discounts. Selecting a plan rechecks your promo code. Setup remembers your VPN app for each platform and account on this device.
- **Renew.** A reminder can include a Telegram Stars invoice for the same plan. Check an existing invoice without creating a new one. If a subscription is awaiting delivery, wait for activation. When paying from the referral balance, review any changed balance before confirming again.
- **Purchases.** Search all pages by order number, type and delivery status. Copy an order number or open support with a summary. Review the message before sending.

<details>
<summary><strong>Extra slots and data</strong></summary>

<p align="center">
<a href="docs/gallery/extra-en.png"><img src="docs/gallery/extra-en.png" width="36%" alt="Extra device slots"></a>
<a href="docs/gallery/packs-en.png"><img src="docs/gallery/packs-en.png" width="36%" alt="Data packs"></a>
</p>

The price of an extra device slot depends on the remaining term, with a one-month minimum. Enable data packs to sell additional gigabytes. Unused purchased data carries over at renewal. Special locations can have their own data allowance.

</details>

<details>
<summary><strong>First visit, renewal reminder and expired plan</strong></summary>

<p align="center">
<a href="docs/gallery/new-en.png"><img src="docs/gallery/new-en.png" width="32%" alt="First visit"></a>
<a href="docs/gallery/soon-en.png"><img src="docs/gallery/soon-en.png" width="32%" alt="Two days left"></a>
<a href="docs/gallery/ended-en.png"><img src="docs/gallery/ended-en.png" width="32%" alt="Expired subscription"></a>
</p>

Offer one free trial per account with its own duration, device limit and data allowance. You can require membership in one or more Telegram channels for the entire store or just the trial.

</details>

### Sign in on Android

FURAI Android can sign in through explicit confirmation in your Telegram bot.
The app and bot display a matching code and device name. A request expires after
five minutes and can issue a session only once. The native client uses the same
profile, loyalty rules, subscription and device limits as the existing shop.

Manage sessions in the app or send `/mobile_sessions` in a private chat with the
bot. Native access is available after a normal update when HTTPS and the bot are
configured. The new client needs no separate `android_client.py` module. Set
`MOBILE_AUTH_ENABLED=false` to disable native access; Telegram session recovery
remains available.

[Protocol, configuration, session lifetimes and Kotlin example](docs/android-telegram-auth.md)

**App download.** The owner can make a finished APK available for download.
Distribute only a verified build with the intended package identifier and signing
certificate; VPN Seller does not sign APKs or replace an existing signing key.
The downloadable version is configured separately.
[How to enable downloads in Telegram](docs/android-app-download.md).

On Android the official FURAI Mini App can open the FURAI VPN 0.9.0 home screen,
country-filtered servers, usage history or connection check without sharing the subscription link.
On your return, the Mini App checks whether the shop issued new settings. Check the VPN
connection on your phone. Under Diagnostics, review or copy a support report or start a draft in chat.

Locations can suggest spelling corrections, broaden the search without clearing the query,
and compare server load. In Island, open the comparison table for locations or favourites,
then select Compare countries. Choose two to four countries with recent VPN checks.
On Android, open your selection in FURAI 0.9.0, choose one subscription and start the TCP test.
On other platforms, copy the selected country names and codes.

In the Island home layout, open Traffic and select Explore data use.
Adjust daily usage to see whether the remaining data would last until the plan expires.

The [Android account app](examples/android-telegram-auth/README.md) shows subscription details, traffic, locations and devices. Sessions can also be managed in the Mini App profile. A separate VPN client is required to connect.

## Owner dashboard

<p align="center">
<a href="docs/gallery/overview-en.png"><img src="docs/gallery/overview-en.png" alt="Revenue, active plans and recent orders"></a>
</p>

Start with the **Needs attention** queue. Open orders awaiting delivery, servers with problems or subscriptions expiring within 72 hours. Pick a point on the revenue graph to see that day's paid orders and export them to Excel.

| Area | What you can do |
| --- | --- |
| Quick search | Press `Ctrl+K` or tap the magnifier to search by section, `@username` or `#order`. Results respect staff permissions. |
| Orders | Filter by exact status or order number. Check the amount in the original currency, payment reference and delivery state. Return from a customer profile to the same list. |
| Users | Search by name or ID, filter by subscription status, grant access manually and export customers. |
| Analytics | Compare acquisition sources, plans and payment methods. Track paid conversions, renewals, churn and lifetime value. |
| Mobile | Open the dashboard from Telegram, check sales, find orders and review server health. |

<details>
<summary><strong>Mobile dashboard and order history</strong></summary>

<p align="center">
<a href="docs/gallery/stats-en.png"><img src="docs/gallery/stats-en.png" width="32%" alt="Sales on mobile"></a>
<a href="docs/gallery/purchases-en.png"><img src="docs/gallery/purchases-en.png" width="32%" alt="Order list"></a>
<a href="docs/gallery/launch-en.png"><img src="docs/gallery/launch-en.png" width="32%" alt="Launch progress"></a>
</p>

<p align="center">
<a href="docs/gallery/admin-orders-en.png"><img src="docs/gallery/admin-orders-en.png" alt="Order search, delivery and export"></a>
</p>

[Daily reports and Excel exports](docs/guide.en.md#daily-results-and-excel-export)

</details>

### Customer profile

<p align="center">
<a href="docs/gallery/customer-en.png"><img src="docs/gallery/customer-en.png" width="32%" alt="Customer profile"></a>
<a href="docs/gallery/mobile-usage-en.png"><img src="docs/gallery/mobile-usage-en.png" width="32%" alt="Usage by day and location"></a>
<a href="docs/gallery/personal-en.png"><img src="docs/gallery/personal-en.png" width="32%" alt="Personal pricing and offers"></a>
</p>

<p align="center"><em>Purchases and expiry　·　Usage by location　·　Personal offers</em></p>

The profile shows lifetime payments by currency and counts orders awaiting delivery or being processed. Review the plan, savings, loyalty tier, acquisition source, devices, import times and data usage.

Note and message drafts stay in memory in the current tab for each customer. If another operator edits the note first, compare both versions before saving. Check the customer's name and ID before confirming a block or resetting devices.

**When a customer replaces a phone**, an operator can check for a free slot, help unlink the previous device and check whether the new client fetched its settings. Owners can adjust expiry and limits, retry synchronisation, block access or make a personal offer.

<details>
<summary><strong>Manual access and bulk changes</strong></summary>

<p align="center">
<a href="docs/gallery/admin-users-en.png"><img src="docs/gallery/admin-users-en.png" alt="Customer search and subscription filters"></a>
</p>

Open **Users → New customer** and enter the Telegram ID, duration, limits and optional group. Manual grants create access without an order or an automatic message. Give the link or QR code directly to the intended customer.

Select up to **100 customers** to extend subscriptions, change allowances or groups, block or unblock accounts, or retry synchronisation. Review the proposed changes before applying them. Confirmation expires in ten minutes. The system skips records whose relevant values have changed.

<p align="center">
<a href="docs/gallery/batch-en.png"><img src="docs/gallery/batch-en.png" width="36%" alt="Bulk renewal preview"></a>
<a href="docs/gallery/pools-en.png"><img src="docs/gallery/pools-en.png" width="36%" alt="Access groups"></a>
</p>

Open the operations log to check the results. If some servers were unavailable, retry just the failed customers.

[Permissions, limits and retries](docs/guide.en.md#manual-access-and-bulk-actions)

</details>

## Plans and payments

Set duration, device slots and data for each plan. Add previous and current prices, a badge and names in both languages. The trial has its own settings. You can also sell gifts, extra slots and data packs.

| Method | Options |
| --- | --- |
| In Telegram | Telegram Stars |
| Cards and local payment methods | YooKassa, FreeKassa, Platega, Pally (PayPalych), Lava, WATA, Tribute, CloudPayments, MulenPay, RollyPay, cisPay |
| Crypto | Crypto Pay (CryptoBot), Heleket, Lave Pay |
| Store balance | Customers can spend referral earnings on their own subscription if allowed by the owner. |

Card, SBP and other options depend on the provider. Multiple gateways can be active together. Customers only see configured methods.

<details>
<summary><strong>Plan editor and payment settings</strong></summary>

<p align="center">
<a href="docs/gallery/admin-plans-en.png"><img src="docs/gallery/admin-plans-en.png" alt="Pricing and free trial"></a>
</p>

<p align="center">
<a href="docs/gallery/admin-pay-en.png"><img src="docs/gallery/admin-pay-en.png" alt="Payment provider settings"></a>
</p>

Enter credentials in the payment settings, the `vpn-seller` menu or `.env`. Configure the notification URL at the provider. An optional integration with Russia's «Мой налог» tracks receipts for eligible payments and flags cases requiring review.

[Gateway settings](docs/guide.en.md#payment-gateways) · [Receipts](docs/guide.en.md#мой-налог-receipts-russian-self-employed) · [Store documents](docs/guide.en.md#documents)

</details>

**Payment received but access pending?** Look up the order number. The store can request a status update from the provider. It tracks payment and delivery separately. When all servers are unavailable, confirmed orders wait in a queue. Delivery resumes when service returns, or an operator can retry from the dashboard.

### Loyalty and discounts

<p align="center">
<a href="docs/gallery/loyalty-en.png"><img src="docs/gallery/loyalty-en.png" width="32%" alt="Progress to the next tier"></a>
<a href="docs/gallery/vip-en.png"><img src="docs/gallery/vip-en.png" width="32%" alt="VIP card"></a>
<a href="docs/gallery/codes-en.png"><img src="docs/gallery/codes-en.png" width="32%" alt="Promo code usage"></a>
</p>

- **Two to eight tiers.** Set names, spending thresholds and percentages. Customers see their tier and progress towards the next one. Previous qualifying personal subscription purchases in the store currency count too.
- **Personal offers.** Set a special base price for one plan, issue a time-limited discount or enable [VIP styling](docs/gallery.en.md#home-screen-states). The gold card keeps the customer's existing plan limits.
- **Promo codes.** Offer a percentage discount, a fixed reduction or bonus days. Set an expiry date, limit the number of uses or restrict a code to first-time buyers.

**Example.** A 1,000 ₽ plan with a 5% loyalty discount and a 15% sale costs 850 ₽. A promo code worth 200 ₽ brings the total to 800 ₽ instead. Bonus days still apply. A newly reached tier takes effect on the next purchase.

[Calculation rules and exclusions](docs/guide.en.md#customer-and-server-controls)

## Servers and network

**[WSS on your own domain](docs/node.md#вход-wss-на-своём-домене).** Test a single node with Caddy using a short-lived key before publishing it to subscribers. Availability on a restricted mobile network depends on the specific endpoint and carrier.

**[Bridge routes](docs/node.md#маршруты-моста).** Start with a single VPS. A bridge can compare TCP Vision and XHTTP on the same exit or use two independent exits. New connections take the faster measured path. An unlimited plan works on bridges without separate data packs.

<p align="center">
<a href="docs/gallery/network-en.png"><img src="docs/gallery/network-en.png" alt="Data usage and top customers"></a>
</p>

| Provider | How it works |
| --- | --- |
| [VPN Seller Node](docs/node.md) | Run the Xray agent on your own server. The dashboard tracks system load, memory, disk and network rates. The node guide is in Russian. |
| [3x-ui](docs/guide.en.md#3x-ui-servers) | Connect versions 2.x and 3.x. Test the connection and choose inbounds in the server form. |
| [Marzban](docs/guide.en.md#marzban-servers) | Connect a panel and select the inbound tags to use for customer access. |
| [Remnawave](docs/guide.en.md#remnawave-servers) | Connect through the API and choose internal squads for customer access. |

**Access groups.** Give a team access to a subset of locations, such as European servers. Assign a group individually or in bulk. Customers without a group can use all standard locations. Refresh the subscription to see the new set of keys.

**Monitoring.** Compare daily traffic, select a location and open a high-usage customer profile. Hourly peaks help distinguish an evening spike from sustained overload. Export samples as CSV. Online totals count a customer on each server where they are active.

<details>
<summary><strong>Peak hours, maintenance and availability</strong></summary>

<p align="center">
<a href="docs/gallery/nodes-en.png"><img src="docs/gallery/nodes-en.png" width="36%" alt="Network on mobile"></a>
<a href="docs/gallery/hourly-en.png"><img src="docs/gallery/hourly-en.png" width="36%" alt="Hourly peaks and CSV export"></a>
</p>

<p align="center">
<a href="docs/gallery/admin-servers-en.png"><img src="docs/gallery/admin-servers-en.png" alt="Server capacity and controls"></a>
</p>

- Compare average and peak load over a day, a week or 30 days. With enough history and sustained growth, the panel estimates when capacity may run out.
- Schedule maintenance. On refresh, the store temporarily hides a location if another one of the same type is available.
- Optional first-import distribution makes a server with spare capacity more likely to appear first. Existing sessions stay on their servers.
- The store checks the panel and the VPN port separately. Add external probes in different regions and receive outage notifications.
- During a service incident, post a notice, pause new sales and trials, and continue processing paid orders. Automatic emergency mode can respond to a prolonged network-wide outage.
- Allow a grace period of up to 30 days on paid plans. Telegram-only access after expiry requires a dedicated inbound or squad.

[Metrics and groups](docs/guide.en.md#network-and-access-groups) · [Automatic hiding](docs/guide.en.md#vpn-check-and-auto-hiding) · [Load](docs/guide.en.md#server-load)

</details>

### Customer import

Already selling subscriptions manually? Go to **Servers → Move customers in** to review accounts from 3x-ui, Marzban or Remnawave. Select the records to transfer along with their expiry dates and remaining data.

The store matches known Telegram IDs automatically. For everyone else, the owner gets a single-use claim link to share. Send each link privately because the first person to open it can claim the subscription. The original panel record stays in place.

## Store design

<p align="center">
<a href="docs/gallery/look-en.png"><img src="docs/gallery/look-en.png" alt="Theme editor and live preview"></a>
</p>

The editor renders the Mini App next to its controls. Switch between new, active and expired customer states, try light and dark modes and replay the opening animation before publishing.

Change the logo, text, header, artwork, colours, backgrounds, font, corners, icons, cards, buttons and bottom navigation. The editor includes **14 layouts, 4 home screens and 14 icon sets**. Choose calm or lively motion or turn effects off.

### Themes in Telegram

Send `/theme` in a private chat with the bot. Try [Island](docs/themes/island.json) with its 3D scene and seasonal artwork, or send your own JSON. A ZIP can include separate light and dark logos. Preview different subscription states before publishing. Use the same menu to restore the previous look.

In Island, tap **Enter** even while the 3D scene is loading. Tap the thumbnail on Home to reopen the island or your loyalty tier to preview how the island changes as you progress.

When the service name is set to the default “VPN”, the Mini App uses the Telegram bot’s display name. Enter a custom name in the appearance editor to override it.

[Build a theme archive and upload it](docs/guide.en.md#upload-through-the-bot)

### Six downloadable themes

<p align="center">
<a href="docs/gallery/lagoon-en.png"><img src="docs/gallery/lagoon-en.png" width="32%" alt="Lagoon · contours and glass"></a>
<a href="docs/gallery/cobalt-en.png"><img src="docs/gallery/cobalt-en.png" width="32%" alt="Cobalt · bold numbers"></a>
<a href="docs/gallery/orbit-en.png"><img src="docs/gallery/orbit-en.png" width="32%" alt="Orbit · space"></a>
</p>

<p align="center"><a href="docs/themes/lagoon.json"><strong>Lagoon</strong></a>　·　<a href="docs/themes/cobalt.json"><strong>Cobalt</strong></a>　·　<a href="docs/themes/orbit.json"><strong>Orbit</strong></a></p>

<p align="center">
<a href="docs/gallery/paper-en.png"><img src="docs/gallery/paper-en.png" width="32%" alt="Gazette · newsprint"></a>
<a href="docs/gallery/console-en.png"><img src="docs/gallery/console-en.png" width="32%" alt="Console · terminal"></a>
<a href="docs/gallery/apricot-en.png"><img src="docs/gallery/apricot-en.png" width="32%" alt="Apricot · ticket"></a>
</p>

<p align="center"><a href="docs/themes/paper.json"><strong>Gazette</strong></a>　·　<a href="docs/themes/console.json"><strong>Console</strong></a>　·　<a href="docs/themes/apricot.json"><strong>Apricot</strong></a></p>

1. Open the name below a screenshot. Select **Download raw file** on GitHub or copy the JSON.
2. Go to **Look → Import** in the dashboard. Select the file or paste the text, then review the list of changes.
3. Select **Preview theme**. Save the combination to reuse it later or press **Save** to apply it to the store.

<details>
<summary><strong>Create a theme manually or with an AI assistant</strong></summary>

<p align="center">
<a href="docs/gallery/import-en.png"><img src="docs/gallery/import-en.png" alt="Checking a theme before applying it"></a>
</p>

Export the current style or copy the AI prompt from the editor. It includes an example and the supported values. Send the prompt and a description of your preferred style to an assistant of your choice. The editor sends no requests to a model.

Use UTF-8 JSON up to 32 KB. Only the fields you specify will change. This example sets a layout, colour palette, icon set and animation level.

```json
{
  "format": "vpn-seller-theme",
  "version": 1,
  "name": "Ocean",
  "parts": {
    "layout": "fuji",
    "preset": "ocean",
    "icons": "pulse",
    "motion": "calm"
  }
}
```

Upload media separately. Themes exclude tokens, prices and store links. The editor rejects arbitrary HTML, CSS and JavaScript. Select **Undo import** to restore your previous draft.

[File format](docs/guide.en.md#sharing-themes) · [Editor settings](docs/guide.en.md#look)

</details>

## Analytics and campaigns

<p align="center">
<a href="docs/gallery/admin-stats-en.png"><img src="docs/gallery/admin-stats-en.png" alt="Sales funnel and revenue breakdown"></a>
</p>

**Where customers come from.** Create a separate link for each video, channel or partner. Assign a plan and a saved style to any link. Enter advertising costs to compare new customers, first payments, revenue and cost per paying customer.

**Where customers drop off.** Track first visits, Mini App opens, trials, settings imports, purchases and renewals. Choose a period of 7, 30, 90 or 365 days.

<details>
<summary><strong>Acquisition links, reminders and campaigns</strong></summary>

<p align="center">
<a href="docs/gallery/admin-sources-en.png"><img src="docs/gallery/admin-sources-en.png" alt="Acquisition and revenue by source"></a>
</p>

**Example campaign.** Select people who tried the service but never paid. Write messages in both languages, set a personal discount window and schedule delivery. Check the audience count before launching.

<p align="center">
<a href="docs/gallery/admin-warm-en.png"><img src="docs/gallery/admin-warm-en.png" alt="Sales and automated messages"></a>
</p>

Run a store-wide sale, remind customers about unfinished payments, low data or upcoming renewals, and invite previous customers back. Customise message timing, text and discounts. Automated discount offers start disabled.

[Sources](docs/guide.en.md#sources-where-customers-come-from) · [Analytics](docs/guide.en.md#analytics) · [Notifications](docs/guide.en.md#customer-warm-up)

</details>

### Referrals and payouts

<p align="center">
<a href="docs/gallery/wallet-en.png"><img src="docs/gallery/wallet-en.png" width="32%" alt="Invites and wallet"></a>
<a href="docs/gallery/history-en.png"><img src="docs/gallery/history-en.png" width="32%" alt="Purchase history"></a>
<a href="docs/gallery/gift-en.png"><img src="docs/gallery/gift-en.png" width="32%" alt="Gift subscription"></a>
</p>

Reward an inviter with days or a percentage of the first or every purchase. Configure a welcome bonus for the invited friend, referral verification and a leaderboard. Customers can also buy a plan as a gift and share the code or gift link.

Customers can view their balance and earnings, spend credit on a subscription or request a withdrawal. Set a minimum and payment methods, transfer funds manually and mark the request as paid. Rejected requests return funds to the balance.

[Referral rules](docs/guide.en.md#referral-program) · [Payout dashboard](docs/gallery.en.md#referral-settings-and-payouts)

## Reviews and photos

Tap a star row to filter by rating. You can also turn on **With photos**. The average and chart always reflect all published reviews. Open a photo and swipe or use the arrow keys to browse photos in the loaded list.

The current tab keeps the text and rating until you submit or discard the draft. Attach your photo again after reopening the form. Check for subscription links, QR codes and personal details before uploading. Moderators can publish text independently of the photo.

## Support and staff

Use **Load earlier messages** at the top of the chat to read the previous 50 messages. After a lost connection the app checks whether the server received your question. **Retry** sends the original question with the same ID and leaves your next draft intact. If the server rejects a message after you have started typing another one, **Restore** switches between the two drafts without sending either.

The **Support** inbox refreshes every 15 seconds while visible and idle. Use the draft shortcuts above it to return to unfinished replies. Operator drafts stay in tab memory until reload or logout.

A conversation opens with the latest 200 messages. **Load earlier messages** adds another page. Use the search icon to find text across all loaded messages. Press Enter or Shift+Enter to move between matches.

If the customer writes again during delivery of a reply, their follow-up stays in the queue. If newer messages exist when you try to reply or resolve a conversation, the panel refreshes the thread. Review the new messages before sending or selecting **Resolved** again.

**Open Support from Home in the Mini App.** Type a question or select a suggested topic and add details. An unsent draft stays in the current tab. If the AI helper answers first, tap “Ask for a person” and send the prepared request.

Operators see new messages in the open conversation without reloading. They can open the customer profile, insert a saved reply or mark the question as resolved. Reply to a forwarded Telegram message to answer through the bot. The bot accepts photos, files and voice messages.

<p align="center">
<a href="docs/gallery/chat-start-en.png"><img src="docs/gallery/chat-start-en.png" width="30%" alt="Choose a topic"></a>
<a href="docs/gallery/chat-en.png"><img src="docs/gallery/chat-en.png" width="30%" alt="Support conversation"></a>
<a href="docs/gallery/operator-en.png"><img src="docs/gallery/operator-en.png" width="30%" alt="Operator reply"></a>
</p>

- **Staff.** Grant access by Telegram ID. Assign separate permissions for reporting, sales, customers, support and system settings. The server checks permissions on requests.
- **Optional AI assistant.** Configure an OpenAI-compatible API and enable the assistant in Support. It answers questions about plans, FAQs and subscription status, labels its replies and can hand off to a person. It cannot change access or orders. Enabling it shares messages and relevant context with the selected provider.
- **Store page.** Publish pricing, contact details, seller information, terms and a privacy policy. Adapt templates in two languages, write FAQs and moderate reviews.
- **Restrictions.** Configure Telegram ID lists, limits on trials or purchases, channel membership checks and dashboard login alerts.

[Support chat](docs/guide.en.md#support-in-the-bot) · [Staff permissions](docs/gallery.en.md#staff-permissions-by-section) · [Channels](docs/guide.en.md#mandatory-channel-subscription)

## Telegram commands

Owners can open the menu with `/admin`. The embedded panel verifies the Telegram signature. Browser access uses the dashboard credentials.

| Command | Action |
| --- | --- |
| `/theme` | Upload, preview, publish or undo a theme |
| `/stats` · `/report` | Check store status and get a daily report |
| `/orders` · `/servers` | Review pending deliveries and check servers |
| `/user @name` · `/give 123456789 30` | Open a profile or extend the specified account by 30 days |
| `/trial 7` · `/trial off` | Set a seven-day trial or disable it |
| `/promo SUMMER 20% 100` | Create a 20% code limited to 100 uses |
| `/sale 25 3` · `/sale off` | Start a 25% sale for three days or end it |
| `/broadcast Message` | Draft a broadcast and choose an audience |
| `/diag` · `/emergency` | Run diagnostics or open emergency controls |
| `/backup` | Receive a database archive |

[Bot commands and controls](docs/guide.en.md#running-it-from-telegram)

## Maintenance

| Situation | Action |
| --- | --- |
| Store offline | Run `sudo vpn-seller status` and `sudo vpn-seller logs`. Dashboard diagnostics check the bot, webhook, certificate, database, disk space, payments and background tasks. |
| Backup needed | Run `sudo vpn-seller backup` or schedule daily archives in Telegram. Archives contain customer data and panel secrets. Store them privately. |
| Growing customer base | Review the current database and migration options in the dashboard. Make a backup and test recovery before switching from SQLite to PostgreSQL. |
| New version available | The store checks `VERSION` on `main` and displays release notes. Update from the panel, Telegram or the server menu. Scheduled overnight updates, database backups and code rollback on startup failure are supported. |

[Backups](docs/guide.en.md#backups) · [Updates](docs/guide.en.md#updating) · [Security](SECURITY.md)

## Development

**Python 3.12 · FastAPI · SQLAlchemy · SQLite / PostgreSQL · Docker Compose.** See `app/` for the backend, `web/` for the Mini App and dashboard, and `install.sh` for the installer. Automated checks cover installation scenarios and integrations with test panels.

[Local tests](docs/guide.en.md#development) · [Contributing](CONTRIBUTING.md) · [Report a bug](https://github.com/WWS909/vpn-seller/issues/new/choose) · [MIT](LICENSE)

[↑ Back to top](#vpn-seller)
