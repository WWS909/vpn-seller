# What's new

Each version is a `## X.Y.Z — date` heading with one change per "-" line.
The shop reads this file to tell the owner what is new.

## 1.11.0 — 2026-11-29
- A way in through a CDN on an own server: past the whitelists without a bridge in Russia. The phone connects to a Russian CDN, and the CDN fetches the traffic from your server, which can be abroad. Turn it on in the Node window → Way in through a CDN: pick the CDN (Timeweb, Yandex, Selectel, VK Cloud, CDNvideo/Beget), enter the resource domain the CDN gave you, and customers get one more key, "CDN", in their subscription.
- Each CDN gets its own XHTTP settings, matching what its edge lets through (GET only, header and request size limits). With Timeweb the client asks for a "file", `…/api/v2/sync/stream/index.json`: the CDN forwards such a URL, and the server takes it under the shared path.
- The server gives the CDN its traffic over plain HTTP on a chosen port (80 by default): no domain or certificate is needed on the server. The Node window says what to set as the origin in the CDN dashboard.
- A "Check the CDN" button in the Node window: the shop walks a customer's request itself — does the server answer the CDN on its port, does the CDN domain resolve, do requests through the CDN reach the server, does the CDN cache answers, and for Selectel, does POST pass. For each problem it says what to fix in the CDN dashboard.
- When the CDN is turned on for a server sold without a traffic limit, the window warns: the CDN charges by the gigabyte, so keep it on a separate server marked "Whitelist bypass".
- Hints for Timeweb and Yandex: the origin is the server's IP without HTTPS (with Timeweb switch off "Use HTTPS connection for the origin"), port 80.
- Before applying settings the server checks the new config with the real Xray and that the port is free, so a mistake can no longer cut every customer off. When ufw is on, the CDN port is opened by itself.
- A bridge in a chain reaches its exit over Reality only; the CDN way in is never used for that.
- A Telegram note when your VPN Seller Node server's address leaves the white list (or gets on it). The shop compares the addresses daily against the fresh merge.
- "Address in keys" in the Node window (optional): a domain pointing at the server. Customers' keys lead to the domain instead of the IP, so moving a bridge to a new white address is one A-record change, no new keys.
- "Where customers connect from" in the Node window: how many customers came in the last hour and day from the networks of MTS, MegaFon, Beeline, T2 and Rostelecom. A live test of a bridge under the white lists: which operator lets it through and which cuts it. The server keeps addresses in memory only, cut to /24, and gives the shop totals alone. Needs agent 1.2.0 and an Xray with statsonlineiplist (2026 versions).
- A check against the mobile operators' white list (the community merge ancored/ru-mobile-whitelist: eight public sources minus networks already dropped from the white list; the shop downloads it once a day when it has servers of its own). Under the SNI field of the Node window: is the server's IP on the list, is the mask site, and if it is not, which names of the same site are. "Check the CDN" now says whether the CDN addresses and domain are listed: without that the CDN will not open on mobile under the whitelists. The SNI field suggests big Russian sites from the list.
- A "connect address" for the CDN way in (optional): a CDN node's IP that is on the white list. The key goes to that address while the site name and Host stay the CDN domain, for when the CDN domain gives unlisted addresses. "Check the CDN" walks the same way.
- Routing for Happ and INCY: Settings → Routing. The shop sends a profile with the subscription, and the app itself opens some sites directly and the rest through the VPN. "White list directly" is for whitelist bypass: Gosuslugi, banks, VK, Yandex and the other sites on the white list skip the server, so less paid traffic through a CDN or a bridge, and banks see a Russian address. "All Russian sites directly" is for home internet. An own profile (JSON or a happ://routing/… link) can be pasted, or routing turned off for everyone. Site lists come from roscomvpn (hydraponique), rebuilt daily. Other apps do not get the profile.
- Server agent 1.2.0. Update it with the Update button in the Node window — the CDN section appears after that.
- The CDN settings are adapted from WEB PANEL PROXY 2.9.1 (MIT), see THIRD-PARTY-NOTICES.md.

## 1.10.1 — 2026-11-23
- Fixed: on PostgreSQL the shop owner's app opened with "the server answered 500", and the admin link was gone from the profile. The "no end" date of the owner's access did not fit the database; now it does, and if anything goes wrong with the owner's access the app opens anyway.

## 1.10.0 — 2026-11-23
- The free trial right on the home screen: a "Try for free" button next to "Choose a plan". When someone takes the trial, the days count up big in the middle of the screen with confetti, and the screen updates by itself — no need to reopen the app.
- The app reads its state again when someone comes back from the bot, a channel or a payment page, and without a subscription also every 20 seconds: access given by the bot, an admin or a late payment shows up without a manual refresh.
- Telegram's wide button at the bottom ("Choose a plan") is gone: the screens have their own buttons, and this one appeared on one tab and hid on the next, making the menu jump on every switch.
- The header with the logo and profile is lower.
- The owner's access: whoever's Telegram ID was given at install has a subscription with no end, no device and no traffic limit, on every server. It is not a plan — it cannot be bought, it is in no list and not counted as a customer; in the app the owner sees "∞" instead of days.
- Moving customers in from a panel: Servers → "Move customers in". The shop reads the customers from 3x-ui, Marzban or Remnawave (the panel is not changed). Those with a Telegram ID get the subscription in the shop at once; for the rest the shop makes personal links — the days go to whoever opens the link, once. Exactly the days and traffic left are moved; a longer subscription in the shop is kept.
- Two new styles: "Poster" (a Swiss poster: no cards, heavy rules, a huge figure of days) and "Notebook" (squared paper, hand-drawn outlines, handwritten titles, a highlighter). Two new home pictures: "Northern lights" and "Taiga".

## 1.9.1 — 2026-11-22
- An own server installs even when GitHub does not open from it (it happens with some hosters). The installer takes Xray from GitHub first and, failing that, from the shop: the shop keeps a copy of Xray and hands it to its servers. The file is checked against the release checksum.
- The installer no longer downloads the official XTLS script: it installs Xray itself, with the same systemd service.

## 1.9.0 — 2026-11-22
- Own servers without 3x-ui (VPN Seller Node). Servers → Add → Own server: one command on a fresh server installs Xray, VLESS Reality (XHTTP on 8443 and TCP Vision on 443), turns on BBR, fixes DNS and prints a `vsnode://…` line to paste into the shop. Everything else is done from the panel: customers are added and removed without restarting Xray, traffic is counted, and the server itself stops people whose time or gigabytes ran out.
- The Node button of such a server: the site it poses as (SNI), the browser fingerprint, ports, XHTTP and TCP on/off, new Reality keys, torrent blocking, restart. New keys reach customers through the subscription at once.
- A chain for the whitelists: a server in Russia becomes a bridge and sends all traffic on to an exit server abroad (VLESS Reality XHTTP between them). The bridge opens Russian sites directly itself. One choice in the Node window turns it on.
- The shop talks to the server over HTTPS with the server's certificate fingerprint and a token; the server needs no domain.
- The server watches Xray itself and restarts it when it stops answering. The Node window shows CPU, memory, disk and the server's traffic; a new agent goes to the servers with one button from the shop, customers stay connected.
- Servers from the chat with the bot: /servers → ⚙ on an own server — status, restart Xray, update the agent, turn the chain on and off.
- A 3x-ui server can be moved to an own server: `sudo bash node.sh --shop https://your-shop --takeover`, then add it in the shop and press "Push customers".

## 1.8.0 — 2026-11-09
- Choose the database: the installer asks a sixth question — SQLite (built in) or PostgreSQL (for a bigger shop). It looks at the server's memory and suggests one.
- Move to PostgreSQL at any time: admin → Database → one button (or the `vpn-seller` menu). A backup comes first, then the copy with every table counted; on any error the shop goes back to SQLite by itself and nothing is touched. The pause is usually under a minute, and a Telegram message tells how it went.
- A new Database page in the panel: which database, how many customers, its size, the server's memory. When the shop has many paying customers, the overview suggests the move.
- The `vpn-seller` menu shows which database the shop runs on.
- Look: a new Ticket style (a boarding pass: notched edges, perforations, the price on a tear-off stub), four new home pictures — Mountains, Lighthouse, Planet, Dunes — and a Falling stars effect. All in the shop's colour, dark and light.
- Plain messages to the bot no longer become support requests. The bot answers them with Open and "Write to support" buttons; only what is written after that button or the `/support` command goes to support. After support answers, the customer can just reply — the chat stays open for 12 more hours.

## 1.7.1 — 2026-11-09
- Three new styles that change more than colours. Newspaper: ink on newsprint, rules instead of cards, plans as a dotted price list, a hatched calendar, solid-ink buttons. Brutal: thick outlines, hard shadows, sticker labels, buttons that sink into their shadow, a tilted tag on the best-value plan. Terminal: a console — monospace in your colour, dashed frames, a cursor after the headline, [ buttons ]. All light and dark.
- Choosing a style sets a heading font that suits it: Old Standard for Newspaper, Dela Gothic for Brutal, DotGothic16 for Terminal. A font you picked yourself stays.
- 18 new fonts with Cyrillic, 50 in all. Serif: Old Standard, Cormorant, Zen Antique. With character: Podkova, Jura, Kelly Slab, Dela Gothic. A new Unusual group (headings and prices in the app only): Rubik Mono, Ruslan Display, Handjet, DotGothic16, Rubik Glitch, Rubik Doodle Shadow, Seymour One, Train One, Underdog, Caveat, Shantell Sans.
- Fixed: faces with a single weight (Russo One, Yeseva One and the new ones) are no longer made bold by the browser, so the strokes stay clean.
- Header: the colour of the bar with the logo — as the style, your colour, a gradient, a colour of its own or a picture. The text colour is picked for you; Telegram’s top bar takes the same colour.
- Picture on home: City, Bauhaus, Contour map, Waves, Star chart — drawings in your colour that follow light and dark by themselves. Or your own picture (PNG, JPEG, WebP up to 4 MB), which can also go into the header.
- Buttons: six shapes over any style — Key, Stamp, With an arrow, Ticket, Pixels, Double outline.
- Feedback on press: a light tap of the phone on buttons and choices — it can be turned off.
- Entrance: the blocks come in from below, with a spring, from the side, out of a blur or unfolding; the same on a tab switch. The panel plays the chosen one at once.
- Confetti in your colour after a payment, if you like.
- Seasonal effect: falling leaves and petals besides the snow.

## 1.7.0 — 2026-11-09
- The look constructor is rebuilt around two main parts: Home screen and Style. The Pass, Poster and Tiles layouts of 1.6.0 are gone (shops that chose them get Classic back).
- Three new home screens: Answer (“Works until Dec 26”, one button and a short list), Term (a calendar to the end of the subscription with renewal right there) and Devices (connected devices, free places, “Connect one more”). The words and the main button change when the subscription is ending, has ended or the traffic is used up.
- A new Clean style: light like Telegram’s lists, dark when Telegram is dark; the shop’s colour only on buttons. Choosing it sets the heading font to Golos.
- A new font: Golos (one face for headings and text).
- Devices get their own drawing: a phone, a laptop or a TV — from what the VPN app reports.
- Lines like “iOS 18 · Happ · today” now use commas; “Total for 1 year” instead of “Total · 1 year”.
- The “Connect a device” sheet in the Clean style: “Phone and computer / TV” is a segmented switch like on an iPhone; “Reset the link” is a quiet button, not a second big one.
- On the new home screens someone without a subscription is offered the free trial, when the shop has one.
- The panel’s preview shows two more states: Ending and Ended.
- Fixed: the older single “channel” field works again when it is set on its own after the channel list was saved.
- Three more styles: Soft (after Material, like Android: surfaces tinted with your colour, pill buttons, a pill behind the chosen tab), Brand (your colour across the top like a bank’s app; Telegram paints its header the same) and Large (larger text, high contrast, big buttons and clear outlines — easy to read). All work with any home screen, light and dark.
- A Cosmos style, like VPN sites: a night ground lit by your colour, glass cards with a thin coloured edge, large gradient prices, the main button in a gradient to pink, pill captions with a lit dot. The best-value plan wears a “Best choice” ribbon. There is a light version.

## 1.6.0 — 2026-11-09
- Screen layout — the new main setting of the look. Besides Classic there are four layouts that change how the screens are built, not the colour: Like Telegram (lists and the system font), Pass (the subscription is a card with a date, a tear-off line and a barcode), Poster (a colour block and very large type) and Tiles (colour squares like a phone's home screen).
- The new layouts have no caps labels over headings, no dots after titles and no glow; they bring their own background and cards.
- In the panel each layout has a sketch of the screen, and the chosen one shows at once in the phone on the right.

## 1.5.0 — 2026-11-09
- Fonts: 30 pairs with Cyrillic, grouped in the panel — plain, serif, with character, for special looks. New: PT Sans, PT Serif, IBM Plex Sans and Mono, Fira Sans, Ubuntu, Jost, Commissioner, Lora, Literata, Roboto Slab, Oswald, Russo One, Tektur.
- Your own font: type in any Google Fonts family for headings and numbers; the panel checks at once that it exists and has Cyrillic.
- Icons: two new styles — "Colour tiles" (a white drawing on a square of its own colour, like a phone's settings) and "In rings".
- Fixed: the Montserrat, JetBrains Mono, Comfortaa, Playfair and Yeseva One pairs never loaded their text font (Golos) — the text fell back to the system font.
- The GitHub page: the @Cristal_vpn_app demo shop, installer and server-menu screenshots, a comparison with a bot, a diagram of how it works.

## 1.4.0 — 2026-11-09
- Mandatory subscription: several channels can be added (up to five) — a person joins each, the mini app has a button per channel.
- Traffic top-ups became a feature of their own: Settings → Traffic top-ups, off at first. Off — when the traffic runs out, a renewal is offered.
- Admin overview: until the first sales, the revenue and plan charts show a pale example with a note instead of being empty.
- Server menu: the previous logo; every item has a way back (a Yes / Back choice, 0 while entering keys cancels with nothing changed).

## 1.3.0 — 2026-11-09
- A new server menu (vpn-seller): the VPN SELLER name, a coloured logo, the shop's card on top — running or not, the version and whether a new one is out, the address, today's purchases and revenue, customers, the last backup, free space.
- Menu items are grouped. New ones: restart, restore from a backup (pick from a list), send the last 24 hours, night auto-update, what's new, free up disk space.

## 1.2.1 — 2026-11-08
- Security: the client address from X-Forwarded-For is taken only from our own proxy (Caddy, cloudflared, nginx), so the admin login limit cannot be dodged with a made-up header.
- Security: without SECRET_KEY (the shop started by hand, without the installer) the shop makes its own random key in data/ and uses it instead of an empty one.
- The server form warns when the panel certificate check is off.
- Gift code activation is rate limited, like the Code field.
- Fixed: WATA payments needed the cryptography package.

## 1.2.0 — 2026-11-08
- Daily results in Telegram: every evening the owner gets a report — revenue and purchases of the last 24 hours against the day before, new people, what ends tomorrow and what needs a look. In the bot — /report.
- Excel export: orders for any period (with a total — for bookkeeping and taxes) and the customer list. Inside Telegram the file comes to the chat.
- Abandoned payment reminder: if someone started paying and didn't finish, after an hour the bot reminds them once with a Finish the payment button.

## 1.1.0 — 2026-11-08
- Updates from GitHub: the shop finds a new version itself, sends "what's new" to Telegram and updates with one button — in the bot or in admin → Updates.
- A database backup is made before an update; if the new version does not start, the shop goes back to the previous one by itself.
- Optional automatic update at night, at the hour you choose.
- No finished themes: the look is built from parts — colour, background, font, corners, icons, cards, animations, opening screen.
- Colour is any accent with a dark background; the colour dots stay as quick picks.
- Whitelist bypass: paid gigabytes in plans and extra packs.
- Payments are set up right in admin → Payments; RollyPay and cisPay added.
- The extra device price is charged for every month of the subscription.
- A new admin overview: revenue by day, plans, recent sales, server load.
- One-tap adding of the subscription to the app: Happ, v2RayTun, INCY, OneXray, Karing, Hiddify.
- Promo codes of any shape: letters, digits, signs.

## 1.0.0
- The first version.
