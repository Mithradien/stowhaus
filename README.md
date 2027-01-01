# Stowhaus

**English** · [Svenska](README.sv.md)

**Your home's inventory, receipts and household finances, on your own server.** Know what you own, where it is, what it has cost you and who owes whom.

Stowhaus started as an app for numbered storage boxes with QR codes and has grown into one app for the whole household. It runs in Docker with SQLite and works on phones, tablets and computers.

> The app's user interface is in Swedish. UI labels are quoted in *italics* below.

## What it does

- 📦 **Storage boxes:** numbered boxes, QR labels, photos, AI suggestions for the contents, seasonal swaps, moving mode and packing lists.
- 🧾 **Inventory and receipts:** read receipt lines with Tesseract OCR (or optional AI vision), deduct discount lines, approve what should become inventory and skip the rest. Warranties, manuals, maintenance and an insurance report.
- 💰 **Household budget:** fixed costs, subscriptions, bills, loans and credit purchases (by loan type) with agreement OCR, a yearly overview with monthly trend and CSV export.
- 🤝 **Shared finances, private where it matters:** your own budget or the shared one, split 50/50, by percentage or with a fixed amount, a who-owes-whom box, and private posts and receipts.
- 📈 **Looking ahead:** incomes, what is left to live on, a buffer check, a radar for what is coming up and price history, including everyday goods from skipped receipt lines.
- 🛒 **Shopping list** with a self-learning product catalog, store aisles and frequent items.
- 🏷️ **True cost of ownership (TCO)** for items linked to budget posts.
- 🏠 **Home Assistant** devices, consumables, lending and notifications.
- 🔒 **Self-hosted and local-first:** admin, adult and child roles, trash bin, nightly backups and restore, hardened by default.

No cloud is required: AI is off until you choose a provider. If you choose Anthropic or an OpenAI-compatible service, what you ask it to read is sent there.

**Contents:** [Installation](#installation) · [Configuration](#configuration) · [Features](#features) · [Security and data](#security-and-data) · [Development](#development)

## Installation

### With Portainer

1. *Stacks → Add stack*, name it `stowhaus`, choose *Git repository*.
2. Repository URL `https://github.com/Mithradien/stowhaus`, reference `refs/heads/main`, compose path `docker-compose.yml`.
3. Add the environment variables `APP_PASSWORD` (at least 8 characters) and `BASE_URL` (for example `http://192.168.1.10:8088`), plus any others you need.
4. *Deploy the stack*. Open the address on your phone and choose "Add to Home Screen".

### With Docker Compose

```bash
git clone https://github.com/Mithradien/stowhaus
cd stowhaus
cp .env.example .env    # set APP_PASSWORD (min. 8 characters) and BASE_URL
docker compose up -d --build
```

Then open `http://<server-ip>:8088`. The first sign-in (a name of your choice plus `APP_PASSWORD`) creates the admin account.

**Set `BASE_URL` correctly before printing labels.** If the address changes, the labels have to be printed again.

### Live camera scanning (HTTPS)

The live camera needs HTTPS: open `https://<server-ip>:8448`. The certificate is self-signed, so each phone shows a warning the first time. To avoid it, put `tailscale serve` or a reverse proxy with a real certificate in front of port 8088.

## Configuration

Set these in `.env` or as environment variables in Portainer. See [.env.example](.env.example).

| Variable | Default | Description |
|---|---|---|
| `APP_PASSWORD` | (required) | At least 8 characters, or the app will not start. Used for the first sign-in and for password resets. |
| `BASE_URL` | empty | The address your phones use. It is encoded in the QR codes. |
| `STOWHAUS_PORT` | `8088` | HTTP port on the server. |
| `STOWHAUS_HTTPS_PORT` | `8448` | HTTPS port, needed for live scanning. |
| `TZ` | `Europe/Stockholm` | Time zone for nightly backups and notifications. |
| `OCR_LANG` | `swe` | Tesseract language. The Docker image includes `swe` and `eng`; combine as `swe+eng`. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | Behind a reverse proxy only: the proxy's IP as seen from the container. |
| `BACKUP_PATH` | own volume | Folder for nightly backups, preferably on another disk. |
| `AI_PROVIDER` | `none` | `none`, `anthropic` or `ollama`. |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | empty, `claude-haiku-5-5` | For `anthropic`. |
| `OLLAMA_URL`, `OLLAMA_MODEL` | `http://host.docker.internal:11434`, `qwen2.5vl:7b` | For `ollama`. |

**Database:** schema v20. Migrations run automatically at startup, after a copy of the database has been saved. An older version of the app refuses to start on a newer database. To rehearse an upgrade on a copy of your data, see [docs/TESTA-MIGRERING.md](docs/TESTA-MIGRERING.md) (in Swedish).

### AI (optional)

Choose service, key and model in the app under *⚙️ Inställningar* (Claude, OpenAI-compatible or Ollama). Settings saved there take precedence over environment variables. Keys are stored unencrypted in the database, so protect the data volume. They are not included in backups. Only admins can see and change them.

With `ollama`, pictures stay at home. Run `ollama pull qwen2.5vl:7b` first; it needs a reasonably powerful machine and must be reachable from the container (on Linux: `OLLAMA_HOST=0.0.0.0`).

AI is used to suggest box contents from a photo, read type plates, receipts, bills and credit agreements, and for *✨ Fråga AI* ("Ask AI").

## Features

### Boxes and storage

- **Overview:** search, scanning, key figures, to-dos, value per room, season and recent activity. It refreshes every minute, so it works on a wall tablet.
- **Box numbers:** a new box gets the lowest free number. A deleted box's number is freed only once nothing from it remains in the trash. An old label with that number then leads to the new box.
- **Search** covers boxes, inventory, consumables, open loans and Home Assistant devices. **Ask AI** finds things by meaning ("something to wear in the snow"). It sends names, tags, notes, categories, maker and model, but no photos, serial numbers, prices or loans. Limit: 15 questions per person per hour (admins can change it).
- **Photos** get thumbnails automatically. Adults can delete a box photo; this is immediate and skips the trash.
- **Voice input:** say what you are putting in a box and approve the list before saving. The in-app microphone needs HTTPS and internet, since the browser sends audio to its speech service.
- **Lending** of items from boxes, inventory or anything else, with due dates.
- **Forgotten boxes** (untouched for a year) and **clear-out** lists for things to give away, sell or throw out.
- **Packing lists** and **moving mode:** assign rooms, mark boxes as packed, loaded, arrived or unpacked, and print labels with the room.
- **Places and categories** can be added, renamed and removed; renaming follows everything in them.

### Inventory and receipts

- **Inventory** for things that are not in boxes: photo, brand, serial number, price, warranty, manuals, recurring maintenance and QR labels.
- **Insurance report** to print or save as PDF, including box contents.
- **Type plate reading** (AI) fills in maker, model and serial number without overwriting what you have entered.
- **Receipts and documents** (adults and admins): photograph a receipt or pick an image or PDF, and link it to an item, a box or a purchase. Unlinked receipts are flagged on the overview. A receipt's amount is a note and does not count towards inventory value.
- **Purchases and bundles:** things bought together share receipt, warranty and total price. If the bundle has a total price it counts once; otherwise each item counts separately.
- **Consumables** with stock levels and reorder limits, optionally linked to an item (filters for the heat pump, say).
- **CSV** export of inventory, boxes and consumables, and import of inventory and box contents. Import never changes existing data and skips duplicates.

#### Reading receipt lines

- By default it runs on your server: the text layer of PDFs, or Tesseract for photos and scanned PDFs (every page, up to 30). Photos are converted to grayscale, shadows evened out and slight tilt corrected; the original is kept.
- *Läs av med AI* appears if an AI service is configured, and sends the receipt only when you press it (photos, or every PDF page as an image together with its text). If the service cannot be reached or answers with something unusable, the receipt is read locally instead and you are told.
- Merchant, date and total are prefilled for you to correct. A warning shows when the lines differ from the total by more than 1 kr, or when no lines could be read. Discounts and deposits (*pant*) that are listed separately count towards the sum but do not become inventory.
- Discount lines are deducted from the item above and marked so you can correct the price. Unclear ones become separate lines to check.
- Nothing becomes inventory until you tick the line and approve. Per line you can create a new item, link to an existing one or skip.
- *Hoppa över resten* ("Skip the rest") skips every unticked line. No inventory is created, but the goods still count in price history.
- OCR makes mistakes. Check names and prices, or type the lines by hand.

### Overview (start page)

Search, scanning, clickable key figures, quick actions, to-dos, value per room, season and recent activity. Adults also get this month's expenses, loans and credits, what is due within 30 days and a donut of cost types with the share of income spent (shared or own budget). Overdue payments, credits without an agreement, price increases (last 90 days) and the trash appear only when there is something to see. Child accounts see no budget figures.

### Household budget

Admins and adults only.

- **Month overview** with totals per category, subscription cost per month and year, and what is unpaid.
- **Fixed costs, subscriptions, bills and purchases.** Photograph or upload a bill to get suggested amount, dates and payee (Tesseract, or AI if you choose). Nothing is saved until you approve it.
- A recurring bill counts in the month it falls due.
- **Recipients:** the Fixed costs page is a catalogue of recipients; recurring bills and subscriptions live under Bills. Each recipient shows its bill count, latest and average, can be marked as direct debit (never overdue) and can warn when an expected bill is missing (aliases, keywords, bankgiro/plusgiro, customer number, expected interval and price tolerance). A scanned bill is matched on numbers, name and keywords first and then on a similar name, and the form is prefilled. A linked bill replaces the expected amount for that period, including a month already marked paid without a document.
- **Autogiro** costs are never shown as overdue. The overview warns when the amount is outside the tolerance, or when no PDF has arrived after the due date for a cost that has had one before.
- **Credit and installment purchases:** enter by hand or photograph the agreement. Shows monthly cost, total cost, what you pay on top of the price, remaining payments and end date. Only the monthly cost hits a given month. The setup fee is part of the total but of no month. The effective interest rate is stored too, and any single payment can be given its own amount (for example a higher first instalment).
  An ongoing purchase with unknown details can be saved with *Saknar inköpspris / första betalningsdatum*: a name or creditor and the monthly cost are enough, plus optionally the remaining months or the last payment date. The monthly cost counts from the month it was added (or from the first payment, if known), interest and fees are not guessed, and a warning says the credit cost totals are incomplete. When you fill in the last of price, first payment and number of months, the box is cleared and it is calculated as usual. If you tick the box on a purchase where all three are filled in, it stays ticked.
- **Loan cards** are collapsed to name, type and monthly cost. The arrow expands one, *Expandera alla* / *Minimera alla* handles the whole list, and the choice is remembered per user on the device. Click the name to edit.
- **Yearly overview:** the last 12 months or a calendar year, with trend, totals and average (always divided by 12).
- **CSV export** for a month or for the yearly period. Incomes are not included in either.
- Budget amounts never count towards inventory value or the insurance report.

#### Shared and private

- *Min budget* shows your private posts plus your share of shared ones; *Gemensam* shows shared posts only.
- A shared post that belongs to another adult (its **person**) is left out of your *Min budget*, both in totals and lists; it still counts in *Gemensam*. Posts for a child or for nobody in particular are unaffected. The person filter is only shown in *Gemensam*.
- A shared post is split 50/50, by salary, by percentage or with a fixed amount for the owner. **Who owes whom?** settles the month's shared posts marked as paid.
- **Common** (*Gemensam (delas inte upp)*) is for costs paid from shared money: counted in full in *Gemensam* and not at all in *Min budget*, with no payer and no debt.
- **Household:** adults can enter an optional monthly salary (visible to all adults) and pick how they share: private, common, 50/50, or a joint economy with another adult. A joint cost is split between those two only: equally, by salary, by percentage, by fixed amount, or not at all (common). Entries split by salary keep the ratio they were saved with; recurring costs and credit purchases follow current salaries. If a salary is missing the split is equal.
- Recurring costs, bills, purchases and credit purchases can belong to a **person** (children too), and the lists can be filtered on it.
- A **private** post, its attachment and its trash entry are shown only to its owner in the app, not even to other admins. This does **not** protect against someone with access to the server or a backup file, or an admin who changes your password.
- Accounts are not included in backups. After restoring on a new server, private posts are visible to no one.

#### Incomes, buffer, radar and price history

- **Incomes** can be monthly, quarterly, yearly or one-off. **Left to live on** is the month's income minus its costs. Incomes are never split: enter your own. A salary entered under **Household** also appears under Incomes, and changes follow in both directions (clearing one removes the other). An income you already have can be linked to a salary; a salary entered before this feature is added when you save the person again.
- **Buffer check** spreads quarterly and yearly costs over twelve months and shows the three most expensive months.
- **Radar** shows due dates and ending warranties within 60 days, and credit purchases with three payments or fewer left.
- **Price history** shows unit price over time for goods bought at least twice, from approved and skipped receipt lines, grouped by exact name.

#### Running bills and price changes

- Set **Löpande** on a bill (monthly, quarterly or yearly) to forecast it ahead, or link it to an existing fixed cost or subscription. A linked bill counts as that period's payment, never on top of the forecast. Matching uses the recipient catalogue and the name, and can be changed before saving.
- A recurring payment without a bill shows as **återkommande** and is never marked overdue. You can skip it or change its amount for a single month. A scanned bill for the same recipient and month takes its place. A recipient with an interval but no running bill is shown with its last amount and is not counted in any total.
- If the amount differs, choose **new level** (saved in the price history, applies from that month) or **temporary fee** (level unchanged). Changing a cost's amount by hand is logged too, unless marked as a correction.
- **Price history** shows each cost's changes and, per year, the increase in kronor and percent and the number of increases. The latest change can be undone.

#### True cost of ownership

Link a fixed cost, subscription, bill, purchase or credit to an item. The item's page then shows purchase price, interest and fees, other costs, total and cost per month.

- The inventory purchase price is unchanged, so the insurance report is not affected.
- A credit counts the whole agreement's interest and fees up front (on early payoff, only the payments made).
- A linked purchase with the same amount and date as the item is treated as the purchase itself and not counted twice.
- Figures are the household's full cost, not your share. Other people's private posts are never included.

### Shopping list

- Type in the quick field or tap a frequent item. Items are grouped by store aisle.
- A shared product catalog learns what you buy; adding the same item again raises the quantity.
- Lists can be shared or private. Private rows never teach the catalog.
- With unit prices, an approximate total is shown. Nothing is booked in the budget.
- Clearing checked items moves them to the trash and keeps the catalog.

### Household and integrations

- **Accounts:** *admin* can do everything; *adult* manages all content; *child* can view, search, scan, take out or return items, check off packing lists, use *Ask AI*, and add to and check off the shared shopping list.
- **Home Assistant:** enter the address and a long-lived token under settings to see devices per room, battery levels and unresponsive devices, and add them to inventory. Synced hourly. Stowhaus controls nothing, and the token is not included in backups.
- **Notifications:** a webhook is called at most once a day, after 08:00, with `{"title", "message", "count"}`. In Home Assistant, create a *Webhook* automation (POST, local network only) and use `http://HA-ADDRESS:8123/api/webhook/ID`:

  ```yaml
  action: notify.mobile_app_YOUR_PHONE
  data:
    title: "{{ trigger.json.title }}"
    message: "{{ trigger.json.message }}"
  ```

- **Responsive:** a fixed side menu from 1024 px, tabs on top on narrower screens.

## Security and data

Built for the home network. Do not expose it to the internet without HTTPS and a VPN or similar (for example Tailscale).

### Sign-in and limits

- Everyone has their own account, and the server checks the role on every request. Children can read most things, including prices and serial numbers, but not budget, receipts and documents view, settings, accounts, backups, trash or CSV export.
- Passwords need at least 8 characters and are stored as scrypt hashes.
- After 10 failed attempts in five minutes, the account is blocked from that address for five minutes.
- Signing out ends the session on the server. Changing a password signs out all devices; a device unused for 90 days must sign in again.
- Forgot the password? Open the container console and run `python -m app.reset NAME`; `APP_PASSWORD` then applies to that account.
- A future month looks paid when it is not? `python -m app.future_paid` lists paid entries that lie ahead without changing anything. `python -m app.future_paid --unpaid 12 15` backs up first, then marks entries 12 and 15 unpaid.
- Behind a reverse proxy, set `FORWARDED_ALLOW_IPS` to the proxy's IP. Otherwise everyone appears to come from one address and anyone can lock an account for everybody. Keep `Host` or set `X-Forwarded-Host`.
- Modifying requests from another `Origin` are rejected, and the app cannot be embedded in an iframe.
- Requests without sign-in are limited to 64 kB, uploads to 20 MB, backup restores to 4 GB and images to 40 megapixels.

### Trash, backup and restore

- Deleted boxes, items, inventory, documents and maintenance stay in the trash for 30 days.
- A backup is saved every night after 03:00 and the last seven are kept. Set `BACKUP_PATH` to another disk or a NAS to survive a disk failure.
- A backup zip contains the database, photos and receipts. To restore on a new installation, sign in and choose *Återställ från backup*. Accounts, API keys, tokens and the QR address are not included.
- Data lives in the Docker volume `ladkoll-data` (`<stack>_ladkoll-data` in Portainer). Do not remove it with the stack if you want to keep your content.

The app used to be called Lådkoll. The volume `ladkoll-data` and database file `ladkoll.db` keep their names so existing installations keep their data.

### Duplicates between bills and loans

`python -m app.dedupe` lists bills that are also a loan payment, without changing anything. `python -m app.dedupe --apply` links the safe cases and saves a copy of the database first. In Docker: `docker exec <container> python -m app.dedupe`.

## Development

Python (FastAPI), SQLite and plain JavaScript with no build step. Adding a module: [app/modules/README.md](app/modules/README.md). Plan: [ROADMAP.md](ROADMAP.md) (both in Swedish).

```bash
pip install -r requirements-dev.txt
pytest
```

The OCR test runs when Tesseract is installed and needs the language in `OCR_LANG` (`swe` by default).

## License

MIT, see [LICENSE](LICENSE). The bundled [jsQR](app/static/jsQR-LICENSE.txt) is Apache-2.0, the [Space Grotesk](app/static/spacegrotesk-LICENSE.txt) font is SIL OFL and the [Lucide](app/static/lucide-LICENSE.txt) icons are ISC/MIT.
