# WhatsApp groups to CRM

Copies the WhatsApp groups you choose into the CRM's **WhatsApp** page, while WhatsApp Web is open in
this Chrome. It only reads: it never sends, clicks, opens a group or downloads anything.

## Install (once)

1. In the CRM's command line, signed in as an admin:
   `uv run ghl token create "WhatsApp extension" --scopes "whatsapp:write"`. Copy the token; it is shown once.
2. Chrome → `chrome://extensions` → turn on **Developer mode** → **Load unpacked** → choose this folder.
3. Pin the extension, click it, paste the token, press **Connect**.
4. Open https://web.whatsapp.com, then tick the groups to save and say what each one is.

## Every day

Open WhatsApp Web. It syncs every 30 seconds until you close it.

- **"Files not downloaded by WhatsApp yet"**: open that group and let the pictures load.
- **A red-flag "!" on the icon**: click it to read why. "Needs an update" means WhatsApp changed; the names
  it relies on are all in `reader.js`.
- Older messages appear only if WhatsApp Web has loaded them: scroll up in the group to copy more.
- Unticking a group stops it. What was already saved stays in the CRM.
