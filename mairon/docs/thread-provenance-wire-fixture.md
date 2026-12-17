# Transcript provenance protocol fixture

This is a relay-only slice of the conversation sync plan. It does not enable the client projection, add an endpoint or activate a provider. The stock `imsg` transport remains unchanged: it does not attest which provider row accepted a send or which provider row answers it. Do not infer either relationship from text, a UUID, an inferred GUID in the legacy ledger, a timestamp or a matching attachment.

## Negotiation and data ownership

An already authenticated Instinct thread requester may send `transcript_contract: "scope-receipts-v1"`. Omitted or unknown versions and unavailable or unverified providers return the old page without proof. A caller cannot supply identity, row proof or receipt data. The existing legacy `items` never becomes proof. A capable result keeps legacy `items` unchanged and adds a separate `transcript_proof`:

- `scope`: an opaque binding to the authenticated pairing, verified provider account and configured destination; `epoch` names the current native chat snapshot lineage. No raw provider account or pairing value is serialized. A changed account or epoch cannot reuse the old receipt.
- `native_rows`: canonical row fields from the selected native snapshot, independent of the legacy ledger. Text here is native source text, not the verified presentation of a Mairon envelope. Attachments belong to their actual row; an old follower heuristic does not move them. Tombstones expose no content. A quote target is only reported when the exact target is also independently present in the snapshot page.
- `same_row_receipts`: an immutable, sealed binding in that scope from direction and local logical ID to the exact canonical GUID. The source is a trusted local adapter which supplies independent provider observations, never a network request or a normalized ledger claim. The fixture source is installed only by tests. Repeated proof reads or a relay restart do not make another receipt. Ambiguous first observations are rejected; a later different GUID or inverse claim cannot replace a durable mapping.
- `ledger_overlays`: outgoing body only when an independent source also attests the exact persisted text and upload-intent digest. The receipt never proves a follower attachment by proximity and does not prove an incoming body stored in the legacy ledger. `placeholders` is intentionally empty until a provider independently proves their scoped membership.

Negotiated pages do not reuse legacy cached proof: a provider-account switch or unavailable adapter can occur without a ledger write. The handler still uses the existing authenticated loopback transport. Missing capability means Phase A behavior, not an empty transcript.

## Proof and remaining gate

The contract tests exercise the actual relay HTTP endpoint and SQLite-native row fixture. The mock transport binds a real synthetic send to the row it creates, while legacy delivery behavior remains unchanged. Tests cover negotiated fallback, unauthorized proof claims, independently sourced text/media, wrong direction/account/chat/epoch, competing mappings, reopened receipt storage, and late tombstones/backfill. No test uses a real provider account, data, send, service change or physical device.

This proves the producer shape on an isolated capable mock transport only. The shipping native transport is not enabled, and ordinary history compatibility (especially body/media from old synthetic decorations) is not established. Do not start production Phase B or switch an existing cohort based on this fixture. Real provider-account binding, an authorized local adapter with non-heuristic immutable receipts, and ordinary-history continuity are separate prerequisites.
