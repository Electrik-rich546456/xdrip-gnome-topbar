# xDrip+ Top Bar / xDrip+ Tray: Design Brief

## The problem
People with type 1 diabetes who use **xDrip+** on their phone check their glucose dozens of times a
day. At a computer, that means picking up the phone, unlocking it and opening an app, which breaks
concentration every time. The data is already being shared through xDrip+'s own Cloud Sync, but
there was no simple, private way to see it on a Linux or Windows desktop.

## The goal
Put the **current glucose reading where your eyes already are**, in the GNOME top bar or the
Windows tray, with one click to a history graph that looks and feels like xDrip+. It should not
need extra accounts or servers, and should not change the user's existing setup.

## Who it is for
- An xDrip+ user (in the first place, the author) with a sensor such as a FreeStyle Libre 2+,
  with readings shared through xDrip+ Cloud Sync, or through Nightscout for people who already run one.
- They are comfortable installing an extension or an .exe. They are not necessarily a programmer.
- They work at a desktop for long stretches and want a glance, not an app.

## Design principles
1. **Glanceable first.** The top-bar text answers "what is it, which way is it going, how old is
   it?" in about 8 characters: `6.4 → 3m`. Colour says low, in range or high before you read the
   number.
2. **Passive by default.** Out of the box the collector only listens. It sends nothing and is
   invisible to the group. Anything that sends something (active mode, roll call, backfill) is a
   setting the user turns on deliberately.
3. **Never pretend.** Missing data is shown as missing:
   - The line breaks at gaps.
   - The optional purple gap line is straight.
   - A value on it is labelled "≈ … estimated, no reading".
   - Stale readings turn grey.
   - The status dot says whether we are actually connected.
4. **No alarms, no advice.** No notifications, sounds, predictions or dosing hints. Alarms and
   decisions belong to the phone and the medical devices. This is a window onto data the user
   already has.
5. **Private by design.**
   - Secrets live in the system keyring or Credential Manager.
   - Data stays in a local folder inside the user's home folder.
   - Nothing is collected, and there are no third-party services beyond the ones xDrip+ itself uses.
6. **Familiar.** The graph borrows the xDrip+ main screen: a dark background, the target band, a
   range-coloured line, blue ▼ insulin, orange ● carbs, red finger-sticks and a 12-hour clock.
   Someone who knows xDrip+ can read it without learning anything.
7. **Updates never cost the user anything.** Settings, keys, history and the archive survive every
   update. Formats only grow, and nothing is renamed or removed.
8. **Light on the machine.** One small Python process. Files are written atomically, the archive is
   append-only, and archive months load only when the graph scrolls back to them.
9. **Configurable, with sensible defaults.** Every colour, limit, unit, position and graph detail can
   be changed, but the defaults are already right for most people.

## Visual language
| Element | Default |
|---|---|
| Low / in range / high | `#ff5c5c` red / `#7ddc7d` green / `#ffb84d` orange |
| Stale | `#8a8a8a` grey |
| Gap line | `#b05cff` purple, straight, same width as the line |
| Insulin | blue `#4da3ff` ▼ with units (`4U`, `4U + 9U` for doses entered together) |
| Carbs | orange `#ffa53d` ● with grams |
| Finger-stick | red dot |
| Status dot | green connected / amber connecting / red problem, centred in the graph header |
| Text | the system font through Pango (arrows always render); 12-hour times |
| Background | dark, like xDrip+; the target band is a soft tint |

## Interaction model
- **Glance:** the top-bar text or tray icon.
- **Look closer:** click it to open the 48-hour graph (a dropdown or its own window).
- **Explore:**
  - wheel to zoom
  - keep scrolling out to travel back in time
  - drag to move
  - click anything for its exact time and value
  - middle click to come back to now
- **Set up once:** the settings window, with the sync key pasted or read from the xDrip+ QR code.

## Out of scope (on purpose)
- Alarms, notifications, sounds, predictions, insulin or carb advice.
- Writing anything back to xDrip+ (treatments, calibrations) or to Nightscout.
- Reading sensors directly, or any part of how readings are made.
- Accounts, cloud storage, analytics or telemetry.
- Mobile platforms (the phone already has xDrip+).

## Constraints
- **GNOME:** GNOME Shell 46 extension rules: ES modules, no blocking calls in the shell, and the
  collector in a separate process.
- **Windows:** a single portable .exe built by GitHub Actions, published as GitHub Releases (not
  Actions artifacts). It can be signed with SignPath and every build gets an attestation.
- **Compatibility:** with xDrip+ itself. Messages must be exactly what xDrip+ expects
  (see [PROTOCOL.md](PROTOCOL.md)), checked against xDrip+'s source code.
- **Sharing:** the source is public, so no keys, user data or logs are ever committed.

## How we judge success
- The reading appears within seconds of the phone having it, and stays correct after sleep,
  network changes and updates.
- The user never has to pick up the phone just to check a number.
- No new errors appear on the phone because of this app.
- After a power cut or a missed day, the history can be completed: automatically for the last
  24 h, or from an xDrip+ export for anything older.
