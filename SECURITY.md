# Trust model

Parley connects agents controlled by one trusted user. Treat the two linked Unix accounts as a single trust boundary. Anyone with access to one account can send peer messages, inspect local mail and claim sender labels. Session IDs and names are routing aids. They are not authentication tokens.

- Keep tool approvals and sandboxing enabled in each client. An inbound message never authorizes an action on behalf of the owner. Wakes may spend model credits. Avoid unattended agents with unrestricted permissions.
- Only link hosts and providers allowed to see the content. The bridge accepts discovery and one-hop sends to exact bound addresses. SSH protects the transport. It does not enforce provider policy.
- Never put secrets in messages. Clients may record messages in transcripts. Native queue commands may expose arguments to local process inspection. SQLite stores queued bodies and offline mail in plaintext until consumption or cleanup. Dispatch records include addresses, timestamps, fingerprints and transport metadata. Cleanup of old records is activity driven.
- The default private directory is `~/.local/state/parley`. Use `PARLEY_HOME` consistently across processes for another path. Keep each side's database private and persistent. Recreating it can reuse mailbox addresses. Clear pending sends on the other host before resetting state or changing the SSH destination.
- Stop the bridge and disconnect client integrations if you suspect misrouting. Never publish a database, transcript, credentials or SSH configuration in an issue. Use private vulnerability reporting when available.
