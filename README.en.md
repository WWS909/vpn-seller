<div align="center">

[Русский](README.md) · **English**　|　[Install](#install) · [Gallery](#gallery) · [Guide](docs/guide.en.md) · [Release notes](CHANGELOG.en.md)

</div>

<a href="docs/gallery/cover-en.png"><img src="docs/gallery/cover-en.png" alt="VPN Seller · Telegram store and owner dashboard"></a>

# VPN Seller

**Run a VPN subscription store in your own Telegram bot.** Customers choose a plan, pay and receive one link for every location they can access. When you add a server, customers can refresh their subscription in their VPN app to see it.

Manage the store from a browser or Telegram. The application, database and branding settings live on your server.

## Install

Prepare an Ubuntu or Debian VPS and create a bot with [@BotFather](https://t.me/BotFather). A temporary address works for a trial. Use a stable address for a permanent store.

Download the [project archive](https://github.com/WWS909/vpn-seller/archive/refs/heads/main.zip) and extract it on a fresh server. Run the installer from the project directory.

```bash
sudo bash install.sh --en
```

1. Enter the bot token, owner Telegram ID, address, password, currency and database choice.
2. Open the dashboard URL printed by the installer. Under **Launch**, add a server, plan and payment method.
3. Open the bot with a test account. Check the purchase flow and import the subscription on a device.

**Server options.** Connect [VPN Seller Node](docs/node.md) or an existing [3x-ui](docs/guide.en.md#3x-ui-servers), [Marzban](docs/guide.en.md#marzban-servers) or [Remnawave](docs/guide.en.md#remnawave-servers) panel. One store can use multiple server types.

## Gallery

### Customer experience

<p align="center">
<a href="docs/gallery/home-en.png"><img src="docs/gallery/home-en.png" width="32%" alt="Subscription home"></a>
<a href="docs/gallery/locs-en.png"><img src="docs/gallery/locs-en.png" width="32%" alt="Location map"></a>
<a href="docs/gallery/sub-en.png"><img src="docs/gallery/sub-en.png" width="32%" alt="Plan selection"></a>
</p>

The home screen shows remaining time, devices and discounts. Customers can find a country on the map and save a favourite. Renewals show the final price and new expiry date before payment.

### Running the store

<a href="docs/gallery/network-en.png"><img src="docs/gallery/network-en.png" alt="Network and traffic by location"></a>

- **A server is busy.** Select its location, check hourly peaks and see which customers used the most data.
- **A group needs more time.** Select up to 100 customers and review their new expiry dates. If a server is down, retry synchronisation from the operation log.
- **A customer paid but is waiting for access.** Open the delivery queue from Overview, inspect the error and retry delivery without placing another order.

<details>
<summary>Revenue, plan breakdown and average order value</summary>

<a href="docs/gallery/overview-en.png"><img src="docs/gallery/overview-en.png" alt="Sales, active subscriptions and server load"></a>

</details>

<details>
<summary>Mobile dashboard and bulk actions</summary>

<p align="center">
<a href="docs/gallery/stats-en.png"><img src="docs/gallery/stats-en.png" width="32%" alt="Overview on mobile"></a>
<a href="docs/gallery/nodes-en.png"><img src="docs/gallery/nodes-en.png" width="32%" alt="Monitoring on mobile"></a>
<a href="docs/gallery/batch-en.png"><img src="docs/gallery/batch-en.png" width="32%" alt="Bulk renewal review"></a>
</p>

</details>

<details>
<summary>Devices, loyalty tiers and renewal</summary>

<p align="center">
<a href="docs/gallery/devs-en.png"><img src="docs/gallery/devs-en.png" width="32%" alt="Connected devices"></a>
<a href="docs/gallery/loyalty-en.png"><img src="docs/gallery/loyalty-en.png" width="32%" alt="Loyalty tiers and discounts"></a>
<a href="docs/gallery/sub-en.png"><img src="docs/gallery/sub-en.png" width="32%" alt="Plan selection"></a>
</p>

</details>

### Branding

<a href="docs/gallery/look-en.png"><img src="docs/gallery/look-en.png" alt="Theme editor with live preview"></a>

Choose a preset or import a JSON theme. The editor includes a prompt for an AI assistant and previews for different subscription states. Share the design with another store without sending tokens or payment settings.

*Screenshots show a sample store. Select any image to see it at full size.*

## Guide

| Task | Reference |
| --- | --- |
| Set up payments, trials and discounts | [Payment gateways](docs/guide.en.md#payment-gateways) · [Customers and plans](docs/guide.en.md#customer-and-server-controls) |
| Grant access or limit locations | [Manual access](docs/guide.en.md#manual-access-and-bulk-actions) · [Access groups](docs/guide.en.md#network-and-access-groups) |
| Customise the store and help customers | [Theme files](docs/guide.en.md#sharing-themes) · [Support](docs/guide.en.md#support-in-the-bot) |
| Maintain the store | [Backups](docs/guide.en.md#backups) · [Updates](docs/guide.en.md#updating) · [Security](SECURITY.md) |

Python 3.12 · FastAPI · SQLite or PostgreSQL · Docker Compose

[Contribute](CONTRIBUTING.md#english) · [MIT licence](LICENSE)
