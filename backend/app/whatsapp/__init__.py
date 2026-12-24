"""WhatsApp groups in the CRM (2026-12-23). READ-ONLY towards WhatsApp: nothing is ever sent.

    WhatsApp Web, open in the user's own Chrome
      -> whatsapp-extension/ reads the groups an ADMIN chose, from the page's own memory
      -> POST /api/whatsapp/sync/*  (a token with only the `whatsapp:write` scope)
      -> whatsapp_groups / whatsapp_messages, files under MEDIA_ROOT/whatsapp

* The extension syncs only while WhatsApp Web is open. It never clicks, scrolls, opens a group,
  loads older history or asks WhatsApp for a file: it copies what the page already holds. So a
  picture WhatsApp has not downloaded stays "waiting" until somebody opens that group.
* `match.py`   which Zuper job a message is about. Pure. Not sure = no job, a person picks.
* `service.py` saving, files, and the one reader the page and both assistants use.
* `api.py`     the routes. Nothing here writes to Zuper or queues a job.
"""
