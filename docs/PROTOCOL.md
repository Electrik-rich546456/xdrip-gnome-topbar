# How xDrip+ shares data, and how this app follows it

This is what we learned from **xDrip+'s own source code** (NightscoutFoundation/xDrip, checked in
early December 2026) while building and debugging the collector. Each point names the xDrip+ file
it comes from, so it can be rechecked if xDrip+ changes. Paths are under
`app/src/main/java/com/eveningoutpost/dexdrip/`.

> The sync key is a secret. Nothing here needs it, and it must never be written into the repo, a log
> or an issue.

---

## 1. Cloud Sync in one picture

```
 phone (master)                       xDrip+ sync server                     followers
 xDrip+ ──TCP──▶ jamcm…bluejay.website:25935 ──TCP──▶ other phones, this collector
        ◀───────────────────────────────────────────── (requests: sbr, rlcl, bfr)
```

- Every device in a sync group connects to the same server and subscribes to the group's **topic**.
  The server relays each message to the other members. It cannot read them: payloads are
  AES-encrypted with a key that only the group's devices can work out.
- The phone's side is `cloud/jamcm/Pusher.java` (connection) and `GcmActivity.java` (what to send).
  `GcmListenerSvc.java` handles what arrives. The names still say "GCM" from when xDrip+ used Google
  Cloud Messaging.

## 2. Keys and topic (`GcmActivity.myIdentity()`, `utils/CipherUtils.java`)
- **Topic** = the first 32 hex characters of SHA-256(sync key).
- **AES key** = MD5(*static key* + MD5-hex(sync key)), 16 bytes. The static key is a constant in
  xDrip+'s source (`STATIC_KEY` in the collector).
- **Cipher:** AES-128-CBC, PKCS#5/7 padding, a random 16-byte IV **prepended** to the ciphertext.
  After decrypting, data starting with the gzip magic `1f 8b 08 00` is gunzipped
  (`CipherUtils.decryptStringToBytes`).
- The sync key comes from the xDrip+ settings QR code / "xDrip+ Sync Group" setting. The settings
  window reads it from a screenshot or the pasted text.

## 3. Connection (`cloud/jamcm/Pusher.java`)
1. TCP connect, then send three lines: supported versions (`1,1`), a **device token**, and the
   **topic**. The server answers `OK`.
2. **Line commands:**
   - `M <size> [param]` + binary: a message
   - `N` = received (acknowledge each `M`)
   - `P` ping / `O` pong / `K` heartbeat
   - `CEASE` = server asks clients to stop
3. **Binary messages:** a protobuf `Transport {id=1, type=2 (SYNC_MSG), payload=SyncMsg}`, where
   `SyncMsg {2: action, 3: payload bytes, 4: from, 5: topic}`.
4. **The phone's device token is its Firebase token** (`RegistrationIntentService` →
   `FirebaseInstanceId.getToken()` → `GcmActivity.token`). `Pusher.waitForToken()` won't connect at
   all until it has one. It shows **"Waiting for token"** and retries every 20 s. See §9.
   Our collector uses its own random token (`.collector_token`) and never needs Firebase.
5. The server drops idle connections every few hours. The collector reconnects with backoff
   (5 s doubling to 180 s), and pings after 120 s of silence.

## 4. Payload rules (the part that matters most)
From `GcmActivity.sendMessageNow()` and `Pusher` / `GcmListenerSvc`:
- **The phone encrypts every non-empty payload**, even a short one like a timestamp
  (`CipherUtils.encryptString`). Only empty payloads go unencrypted.
- **Inside the app** payloads are base64 strings. **On the wire** they are raw bytes:
  - sending: `Base64.decode(payload)`
  - receiving: `Base64.encodeToString(bytes)` (`Pusher.getMessage()`)
- **On receiving**, anything longer than **16 characters** (as base64) is decrypted
  (`GcmListenerSvc`, "if (payload.length() > 16)"). If that fails, the phone logs
  **"Couldn't decrypt payload!"** and treats the payload as empty.
- `bgmm` / `btmm` payloads are binary: decrypted, then the last 4 bytes are a CRC32 checksum
  (little-endian) of the rest.

➡ **What we must send:** empty bytes, or `encrypt(aes_key, data)` as raw bytes, never plain text.
Our first backfill request sent the timestamp as plain text. It became 20 base64 characters on
the phone, failed to decrypt and caused that error (fixed in v21 / 1.2.12). The collector's
self-test now checks what the phone makes of every message we send (`phone_receives()`).

## 5. Messages (actions)
| Action | Direction | Payload (after decrypting) | Notes |
|---|---|---|---|
| `bgs` | phone → group | one reading as JSON, `^`-separated if several | `BgReading.toJSON()`: `timestamp`, `calculated_value` (mg/dL), `calculated_value_slope` (per ms), `hide_slope`, `uuid`, … |
| `bgmm` | phone → group | binary batch: protobuf repeated field 1 = reading {1: timestamp (zigzag), 7: mg/dL (double), 9: slope (double), 15: hide slope} + CRC32 | sent when readings come in a burst |
| `btmm` | phone → group | binary finger-sticks {1: timestamp (zigzag), 2: mg/dL (double)} + CRC32 | |
| `nt` | phone → group | a treatment as JSON (`uuid`, `timestamp`, `insulin`, `carbs`, `insulinJSON`, `notes`, `enteredBy`) | on entering or editing |
| `dt` / `dat` | phone → group | uuid to delete / delete all | |
| `amu` | phone → group | `timestamp^activity` | motion, if enabled |
| `sbr` | follower → group | empty | asks for battery levels; the phone answers |
| `rlcl` | either | roll-call JSON (`device_name`, `role`, `battery`, …) | lists followers on the phone |
| `bfr` | follower → master | encrypted newest-timestamp (or empty) | backfill request (§7) |
| `bfb` | master → group | encrypted `id^hexkey` | backfill link. **Secret:** contains a one-off key; never logged or stored |

The collector understands `bgs`, `bgmm`, `btmm`, `nt`, `dt`, `dat`, `bfb`, and ignores the rest.
It only ever **sends** `sbr`, `rlcl` (active mode, hourly) and `bfr` (with Fetch missed readings).

## 6. When the phone sends (`utilitymodels/BgSendQueue.java`, `GcmActivity.java`)
- Only when the phone is **master** ("Be master for followers", preference `plus_follow_master`).
- **Each new reading straight away** (`syncBGReading` → `bgs`), the moment xDrip+ stores it. There
  is no timer or polling.
- If several arrive within **15 s**, the extras are queued and sent as one `bgmm` about 5 s after the
  last one (or immediately if large).
- In practice that's about every 5 minutes (or 4) with a FreeStyle Libre 2+, usually within a second
  or two.
- **Treatments** (`pushTreatmentAsync` → `nt`) and **finger-sticks** (`syncBloodTests` → `btmm`, rate
  limit 4 s) are sent when entered. Battery and roll call are sent only when asked.
- Without a token, sends are refused with **"GCM token is null - cannot sendMessage"** and kept in a
  queue (`gcm_queue`) to send later.

## 7. Backfill (missed readings)
- **Follower asks** (`GcmActivity.requestBGsync`): `bfr` with its newest reading's timestamp. xDrip+
  limits this to once per 5 min (`pratelimit("gcm-bfr", 299)`), with a growing backoff.
- **Master answers** (`GcmListenerSvc`, `bfr` branch), only if `plus_follow_master` is on and its
  newest reading is **newer** than the requester's. Otherwise it logs
  **"We do not have any more recent data to offer than: …"** as an error.
- **`syncBGTable2`:**
  1. takes readings from the **last 24 h, at most 300**, as `BgReading.toJSON` joined with `^`
  2. gzips them, then encrypts with a **one-off random 16-byte key**
     (`DisplayQRCode.uploadBytes`, callback id 2)
  3. posts that (base64 form field `data`) to `xdrip-plus-updates.appspot.com/joh-setsw`, which
     answers with a 32-character id
  4. sends `bfb` = `id^hex(key)` to the group, encrypted with the group key
- **Follower fetches** `…/joh-getsw/<id>` (raw bytes), decrypts with the one-off key, gunzips and
  parses it like `bgs`.
- **Our collector:**
  - asks only when a reading seems missing: after a (re)connect if the newest is over 6 min old,
    otherwise if over 11 min old, at most every 10 min
  - uses a `bfb` only within 15 min of asking
  - caps downloads at 5 MB (a real bundle is about 20–30 KB)
  - never logs the link or key
- Anything older than 24 h: use the **database export** (§10).

## 8. Nightscout (alternative source)
- REST API v1:
  - `api/v1/entries/sgv.json` (readings)
  - `api/v1/treatments.json`
  - `api/v1/entries/mbg.json` (finger-sticks)
- Authentication: `token=` query parameter, or the `api-secret` header holding SHA-1(API secret).
- Polled: readings every 60 s; treatments and finger-sticks every 300 s.

## 9. What the phone's errors mean
| Seen in xDrip+ (Errors / Events, System Status) | Meaning | Caused by this app? |
|---|---|---|
| `GCMlis: Couldn't decrypt payload!` | a message arrived that the phone couldn't decrypt (wrong key, or plain text over 16 chars) | it was, by the old plain-text `bfr`; fixed in v21 / 1.2.12 |
| `We do not have any more recent data to offer…` | a backfill request with nothing newer to send | could be, when asked while up to date; now avoided (§7) |
| `GcmActivity: GCM token is null - cannot sendMessage` | the phone has no Firebase token yet; messages are queued | no; the phone's own state |
| System Status: **xDrip Cloud: Waiting for token**, Status: Connecting | the phone can't get its Firebase token from Google Play services, so it can't connect at all | no |

**"Waiting for token" fix.** The token needs Google Play services to reach Firebase:
- `firebaseinstallations.googleapis.com`
- `fcmtoken.googleapis.com`
- `fcm.googleapis.com`
- `android.clients.google.com`
- `mtalk.google.com`

DNS/ad filters (e.g. AdGuard) can block these. Allow them, for example with
`@@||firebaseinstallations.googleapis.com^` in AdGuard's DNS user rules. Alternatively, exclude
Google Play services and Google Services Framework from filtering. Also check that battery usage is
Unrestricted for xDrip+ and Play services.

**The status dot only shows our link to the server.** If the phone is disconnected, the dot stays
green, but the minutes since the reading keep climbing.

## 10. The xDrip+ database export (`utils/DatabaseUtil.java`, `models/*.java`)
- xDrip+ → Settings → Data Source / Import-Export → **Export Database** gives a `.zip` with
  `exportYYYYMMDD-HHMMSS.sqlite`.
- **Tables used** by `xdrip_db_import.py`:
  - **`BgReadings`:** `timestamp`, `calculated_value` (mg/dL), `calculated_value_slope`,
    `hide_slope`, `raw_data`. Like xDrip+'s graph, rows with `calculated_value` 0 or `raw_data` 0
    are skipped (unless the source never has raw data).
  - **`Treatments`:** `timestamp`, `uuid`, `insulin`, `carbs`, `insulinJSON`, `notes`. Treatments
    deleted on the phone are removed from the table.
  - **`BloodTest`:** `timestamp`, `mgdl`, `state`, a bit field:
    - `1` = valid
    - `8` = undone
    - `16` = overwritten

    Only valid ones that are neither undone nor overwritten are imported.
- A real export (25 Jun – 3 Dec 2026, 14 MB) held about 50,000 readings, 712 treatments and
  39 finger-sticks, and imported in about a second.

## 11. Rules we follow because of the above
- Passive by default: send nothing unless the user turns on active mode.
- Never send plain-text payloads. Never log or store `bfb` contents or the sync key.
- Don't ask the phone for things it can't give (backfill while up to date): every pointless
  request becomes an error line on the phone.
- When xDrip+ changes, recheck §4–§7 against its source before changing what the collector sends.
