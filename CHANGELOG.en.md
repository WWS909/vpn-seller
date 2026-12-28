# Release notes

## 1.5.0 — 2026-12-29

- Daily usage shows the last 7 or 30 calendar days. Select a bar to see locations, jump to peak usage and return to your allowance calculator. Gaps mean no increase was recorded. These measurements combine all packs and follow server time.
- Before making schema changes on an existing shop, the new app creates and verifies a local archive, even on the first upgrade from 1.4.0. Download a separate verified copy before starting with an older installer.
- Owners can create, verify and download a local backup from Updates without sending it to Telegram. The installer reports each step from backup to health check. Updates, restores and PostgreSQL moves share a lock. Automatic updates pause after a failed version check.
- The Mini App bell opens reminders for expiry, data usage and outstanding invoices, plus the latest support reply, purchases, rewards and withdrawal decisions. Open a related screen or filter to unread events. Read status is stored separately per account on this device.
- Data usage now separates the main and extra allowances, remaining data and overages. Incomplete counters prompt a refresh and hide the purchase action.
- Customer profiles have section navigation, lifetime totals per currency and delivery counts. Note and message drafts stay in the current tab. Conflicting note edits show both versions to the second operator.
- Compare plans for a minimum number of devices, including extra slots and automatic discounts. Sort by total, daily price or term. The shop rechecks promo codes after selection. Expired plans no longer promise free renewal of extra slots.
- Each invoice shows the order number, total and a manual status check. Checks resume on reconnection. A late response leaves the current support chat and newer selections untouched. An order being fulfilled no longer shows a payment link.
- The Mini App declines a new subscription checkout while an earlier subscription awaits delivery. Balance checkout checks the displayed balance in the debit itself. A changed balance requires confirmation again. Previously paid orders and provider notifications still go through the delivery queue.
- Search personal purchases by exact order number, product and delivery state across all pages. Returning from a receipt detail restores the list. The admin order desk shows exact statuses and the original currency, preserves the list when opening a customer and offers retry after a read failure.
- Search and sort connected and unlinked devices together. If a change loses its response, refresh the list to verify the outcome. Setup remembers the preferred client by account and platform on the device.
- Customer, conversation and review searches match Cyrillic case variants on PostgreSQL with the C locale. The previous composer stops accepting input as soon as a conversation closes. An incomplete server response leaves the operator’s draft intact.
- Mini App links to support, connection setup and gift redemption survive a failed first load. Reconnecting retries reads. Navigating elsewhere cancels the pending destination.
- Customers can read older messages, continue drafting and retry a send after a lost acknowledgment. The server recognises retries via the new `support_messages.request_id` field and a unique index scoped to each customer.
- Operators can switch between drafts, load history in groups of 200 and search across all loaded messages. The visible queue refreshes automatically. Telegram receives questions and replies of up to 4,000 characters in full.
- Customer follow-ups stay in the queue even if they arrive during Telegram delivery. A stale resolve request refreshes the conversation. If a send is rejected, both participants can recover their original text while keeping a newer draft.
- Select a rating in the review chart, combine it with the photo filter and swipe through published images. The tab saves review text and stars. Choose the photo again after reopening the form.
- FURAI Island builds geometry without an intermediate copy of the entire model, suspends rendering at zero size and adjusts rotational inertia for frame timing.

- FURAI: Mini App minimization and OS visibility independently pause and resume scenery and 3D rendering. Seasonal effects use elapsed time and do not accumulate resize handlers. Long review and loyalty sheets keep the close button visible; failed photo loads can be retried; star selection preserves focus and uses a subtle animation.
- FURAI Island: 21 handcrafted vector icons in regular icon mode, additional country illustrations and a device drawing. Palette, branding, navigation and existing settings are preserved. Faster tab and sheet transitions, unchanged dashboard blocks retain their DOM, and scenery pauses behind sheets and off the active screen. The 3D island avoids redundant framebuffer resets and smoothly continues from a two-finger pinch into a one-finger drag.
- New backups also check the file manifest and row counts for every table; incomplete exports are rejected even with valid ZIP CRCs. Older formats remain readable.
- My reviews now shows your submitted text and separate photo publication status; the public list selects only the fields it displays, not the entire customer record.

- FURAI Island: subtle island animation respecting motion settings; original theme, colours and appearance retained.
- Compatible mobile Telegram clients can open fullscreen with safe areas and an exit control.
- An accessible loyalty card, including for VIP when loyalty is enabled, preserves existing tiers and discount rules.
- Reviews: separate rating composer, sorting, photo filter, pagination, personal moderation status and a separate approval for public photos. Review publication, bonus days and the once-only reward marker are committed atomically. The admin review queue has exact status counts, search, rating/photo filters, sorting, pagination and undo-to-pending. People staff can moderate without opening system settings.
- The owner can activate an already signed Android APK in the Telegram bot; customers can request the file from the bot or Mini App. An official HTTPS release URL can serve as a fallback. The download action recovers after a temporary Telegram identity lookup failure, including for custom-named shops. The owner sees document registration and Mini App availability, can refresh status without losing a draft, open the bot and copy the publish caption.
- Backups: validate ZIP before publishing the archive, use one SQLite snapshot for the database and portable JSON, track Telegram delivery separately, and verify archives from the admin panel. A local pre-update copy no longer suppresses the scheduled Telegram delivery; missing or undelivered archives are flagged.
- Updates stop before downloading code if the database or previous-code backup fails. Concurrent updates are blocked; the actual running version is checked. Incomplete archives cannot be restored.

## 1.4.0 — 2026-12-23

- VPN Seller Node now supports an optional VLESS WebSocket entry with TLS on your own domain. The panel prepares a Caddy configuration and Xray listens on loopback.
- An administrator can issue a separate test key for 10 minutes and 50 MiB, check data usage and revoke it before publishing WSS to subscribers.
- The monthly cost estimate includes fixed fees, included traffic and overage. Verify availability on the target mobile network with a phone.

## 1.3.0 — 2026-12-23

- VPN Seller Node can compare two REALITY routes to one or two exits. New connections use the route with lower measured latency.
- Bridge settings now support current Xray, validate the config before a restart and roll back failed changes.
- The node panel shows recent entry probes, plan metering and an estimate of concurrent streams. Owner subscriptions include eligible metered locations.

- FURAI for Android can request a compact profile during subscription sync. The server skips the map and purchase history for this request. Existing clients keep the full response.

- Background location checks now preserve the map scroll position and button focus. Refreshes keep search suggestions tappable and retain the text selection in the country picker.
- In Island, compare two to four countries from your plan or favourites. See how many servers passed a recent VPN check and the lowest known load. Open your selection in FURAI 0.9.0 to start a TCP test on Android.
- The Android account app adds location search, a Verified filter and a Countries tab. Load readings and VPN checks expire on the open screen.

- If a refresh overlaps a device rename, removal or restore, the Mini App reads the profile again so an older response cannot undo the change on screen.
- The Island layout keeps the close button in reach while scrolling setup, traffic, diagnostics, location and device details. A tall heading scrolls with the content so it leaves enough room on compact screens.
- Choose “I have FURAI 0.8.0” in Setup to check settings delivery after launching the older app manually. Each link also shows page-specific steps when opened in a browser.
- Setup now shows three steps. On return from a VPN app the Mini App checks for a new settings download. The official shop can open the connection check in FURAI. Review and copy a support report even when the in-app chat is disabled.
- The Island data card can split the balance over the remaining days. Adjust daily usage to see how much data would be left or how much more you would need by expiry. The calculation runs on the device.
- Location search suggests spelling corrections. Search across filters without clearing the query. Country codes no longer match part of an unrelated name.
- The Android account example now targets Android 16 and retains support for Android 8. Screen tests cover API levels 26, 35 and 36.
- The Android account example checks plan access, slots and settings delivery for this phone. Suggested alternatives expire with their last successful check. The app checks the plan deadline again before requesting settings.

- During an outage or maintenance, Island shows up to three alternatives from your plan with recent successful VPN checks. The provider’s recommendation comes first, followed by the same country and favourites. Diagnostics can open all verified locations. Switching remains up to you.
- Island home shows the two most recently starred locations on the current plan. Compare status and load for all favourites. Stars stay on this device in separate lists for each Telegram account. The first account to open the Mini App after updating inherits the previous list.
- Location search also checks the other keyboard layout (Russian or English) for words of four or more characters. For example, `офзфт` finds Japan.
- Island now supports a compact map, multi-word location search, status and load comparison, server details and favourites.
- Review traffic across all devices, see an alert at 10% remaining and buy available data packs. Small balances are shown in smaller units, down to bytes.
- Sort devices by name or last refresh. Device details include model, client, first seen and last settings download. Check plan, limits and locations and review a support draft before sending it.
- FURAI VPN 0.9.0 can open its home, country-filtered server list and on-device usage from the Mini App. The bot can open locations and diagnostics from Android. Navigation links contain no subscription credentials.
- A failed refresh shows the last successful update time and retries when the network returns. Expired sessions close account sheets and remove any subscription QR code.
- The support inbox now distinguishes waiting conversations from the New messages button. An expired Mini App session clears private content even when the shop settings request stalls.
- Local 3x-ui panels run Xray control and metrics on separate ports. Updated the Mini App and admin browser scenarios.

- The Island home screen now has quick action cards, an animated VIP emblem, unlimited-plan usage and a location summary. The Verified filter excludes stale checks, outages and maintenance.
- Review Android sign-ins in the Mini App profile and devices pages. Revoke one session or sign out everywhere and cancel pending requests.
- Search devices, check for a new settings download and add diagnostics to an existing support draft without sharing a subscription URL.
- Telegram setup now passes the subscription token in the URL fragment to keep it out of HTTP requests to `/open`.
- The Android account app checks sign-in on return from Telegram and shows plan, traffic, devices and location status.

## 1.2.0 — 2026-12-18

- Added native Android sign-in with a single-use Telegram confirmation, matching code, explicit account-owner consent and an S256-bound app request.
- Native sessions read the existing profile, loyalty data and subscription while preserving plan, device, traffic, grace and Telegram-only rules.
- Access lasts up to 15 minutes; session lifetime is capped at 30 days. Refresh tokens rotate on each use, and reuse revokes their whole session family.
- Customers can list and revoke their own sessions, revoke all sessions, or recover access through `/mobile_sessions`. Normal backup restoration never restores native sessions.
- `/api/mobile/config` reports readiness. Database rate limits work across workers, API activity cleans expired state, and transactional audit events omit credentials.
- Added a Kotlin example, protocol documentation and tests for single use, concurrent requests, rotation, restoration, access boundaries and existing-shop compatibility.

## 1.1.2 — 2026-12-17
- Island shows the mountain, island and sun together. Rotate the scene from the first frame or enter the shop while 3D is still loading.
- Refreshed the day and night artwork, softened idle motion and shortened the transition to Home.
- Island groups devices and traffic on Home. When loyalty is enabled, VIP owners can also see progress towards the next tier. Discount rules are unchanged.

## 1.1.1 — 2026-12-14
- Island appears before the dashboard. If 3D takes too long, the shop remains available and a late intro cannot interrupt it.
- With the default VPN name, the Mini App uses the Telegram bot's display name. A custom store name takes priority.
- Reach support from Home, start with a suggested question, resume a draft in the same tab or ask for a human when the AI helper is enabled.
- Open conversations refresh automatically in the admin panel without interrupting a reply.

## 1.1.0 — 2026-12-14
- Owners can send a JSON theme or a ZIP with logos to the bot in a private chat. Use /theme to preview, publish or restore the previous look.
- The editor now includes Island, an optional interactive 3D scene with seasonal artwork and day and night modes.
- Try the theme with a new customer, an active subscription, one about to expire or an expired subscription.

## 1.0.0 — 2026-12-13
- Customers can choose a plan, pay, connect devices, renew and reach support in the Telegram Mini App.
- Owners can manage orders, plans, discounts and loyalty tiers from Telegram or a browser.
- Server integrations include VPN Seller Node, 3x-ui, Marzban and Remnawave.
- Network shows traffic and server health. Access groups control the locations available to each customer.
- Review bulk changes before applying them and retry synchronisation for individual customers.
- The theme editor supports live previews and JSON import and export.
