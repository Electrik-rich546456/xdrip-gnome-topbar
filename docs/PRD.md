# Product Requirements Document: xDrip+ Top Bar / xDrip+ Tray

| | |
|---|---|
| Product | xDrip+ Top Bar (Ubuntu / GNOME) and xDrip+ Tray (Windows) |
| Owner | Electrik-rich546456 |
| Status | Live: GNOME v21, Windows 1.2.12 (4 Dec 2026) |
| Related | [Design brief](DESIGN_BRIEF.md) · [Functional specification](SPECIFICATION.md) · [Technical specification](TECHNICAL_SPECIFICATION.md) · [Protocol notes](PROTOCOL.md) · [Changelog](../CHANGELOG.md) |

## 1. Problem
xDrip+ users check their glucose many times a day. At a computer, each check means reaching for the
phone. The data is already shared through xDrip+ Cloud Sync (or Nightscout), but there was no
private, lightweight way to see it on the desktop. There was also no way to keep a complete local
history when the phone or computer was offline.

## 2. Goals
1. **G1:** see the current reading, trend and age at a glance without leaving the desktop.
2. **G2:** look back through recent and past history in a graph that reads like xDrip+.
3. **G3:** keep a complete, private, local history, even across power cuts and missed periods.
4. **G4:** never interfere with the user's xDrip+ setup and never cause errors on the phone.
5. **G5:** survive every update without losing settings, keys or data.

### Non-goals
- Alarms, notifications or sounds.
- Predictions, or insulin or carb advice.
- Writing back to xDrip+ or Nightscout.
- Reading sensors directly.
- Accounts, analytics or telemetry.
- Mobile apps.

## 3. Users
- **Primary:** an adult with type 1 diabetes using xDrip+ (e.g. with a FreeStyle Libre 2+) as the
  Cloud Sync master, who works at a Ubuntu or Windows PC.
- **Secondary:** a Nightscout user who wants the same desktop view, or a family member following
  someone's readings on their own PC.

## 4. User stories
| ID | As a user I want to… | So that… |
|---|---|---|
| US1 | see my reading, arrow and minutes since it in the top bar or tray | I don't pick up my phone to check |
| US2 | see at a glance whether I'm low, in range or high, and whether the data is old | colour tells me before I read the number |
| US3 | click to open a 48-hour graph with insulin, carbs and finger-sticks | I can see what happened and why |
| US4 | zoom in, drag through time and click anything for its exact time and value | I can find a specific moment |
| US5 | see where data is missing, and what the readings were either side | I don't mistake a gap for a flat line |
| US6 | set my sync key by pasting it or from a screenshot of the xDrip+ QR code | setup takes a minute |
| US7 | choose mmol/L or mg/dL, my limits, colours and where the item sits | it matches how I work |
| US8 | stay invisible to my sync group unless I choose otherwise | the app doesn't change anything on my phone |
| US9 | optionally appear in xDrip+'s follower list and see battery levels | I know the PC is following |
| US10 | get readings I missed while my PC was off | short gaps fill themselves |
| US11 | keep every reading forever, locally | I have my full history |
| US12 | import my phone's whole history from an xDrip+ export | months of data are available on the PC |
| US13 | scroll back through all that history in the same graph | I can review any day |
| US14 | see whether the connection is working, without a long status line | I can trust what I'm looking at |
| US15 | use Nightscout instead of Cloud Sync | it works with my existing setup |
| US16 | update without losing anything | updating is never a risk |

## 5. Requirements

Priority: **P0** must have, **P1** should have, **P2** nice to have.
Status: ✅ shipped (version), ⏳ planned.

### 5.1 Reading in the top bar / tray
| ID | Requirement | P | Status |
|---|---|---|---|
| R1 | Show value, trend arrow and minutes since the reading, updated within seconds of the phone | P0 | ✅ v4 / 1.0.0 |
| R2 | Colour by low / in range / high; separate value and arrow colours | P0 | ✅ v4 |
| R3 | Show data as stale after a set number of minutes (default 15) | P0 | ✅ v4 |
| R4 | Choose the top-bar position (default: left of the clock) | P1 | ✅ v2 |
| R5 | mmol/L or mg/dL | P1 | ✅ v7 / 1.1.0 |
| R6 | Windows: tray icon plus an optional floating widget | P0 | ✅ 1.0.0 |

### 5.2 History graph
| ID | Requirement | P | Status |
|---|---|---|---|
| R10 | 48-hour graph styled like xDrip+: target band, range-coloured line, insulin, carbs and finger-sticks, 12-hour clock | P0 | ✅ v4 |
| R11 | Dropdown or separate window; resizable; size remembered | P1 | ✅ v4 |
| R12 | Mouse-wheel zoom (remembered), drag to move, middle click for the latest | P1 | ✅ v4 / v9 |
| R13 | Click any item for its exact time and value, in a popup or a line under the graph, without widening the window | P1 | ✅ v9 / v15 |
| R14 | Break the line at gaps; optional straight gap line in a chosen colour | P1 | ✅ v12 |
| R15 | Clicking a gap line shows the time, an **estimated** value clearly marked as such, and the real readings at each end | P2 | ✅ v14 |
| R16 | A connection status dot (green / amber / red), clickable for details | P1 | ✅ v16 |
| R17 | Scroll back through the whole archive. Widest view is a setting (default 48 h); scrolling out further moves back in time | P1 | ✅ v18–v20 |

### 5.3 Data and collector
| ID | Requirement | P | Status |
|---|---|---|---|
| R20 | Follow xDrip+ Cloud Sync as a **passive** follower by default (sends nothing) | P0 | ✅ v4 |
| R21 | Optional active mode: roll call under a chosen name, plus battery requests (hourly) | P1 | ✅ v4 |
| R22 | Nightscout as an alternative source | P2 | ✅ v7 |
| R23 | Rolling 48 h in `history.json`; atomic writes; only one collector at a time | P0 | ✅ v4 |
| R24 | **Keep every reading:** append-only monthly archive, safe against power cuts | P1 | ✅ v13 |
| R25 | **Fetch missed readings** (active): ask the phone only when a reading seems missing, and never cause errors on the phone | P1 | ✅ v16, fixed v21 |
| R26 | Import an xDrip+ database export into the archive, skipping duplicates | P1 | ✅ v17 |
| R27 | The collector fills its 48 h from the archive on start | P1 | ✅ v17 |

### 5.4 Setup, security, updates
| ID | Requirement | P | Status |
|---|---|---|---|
| R30 | Sync key in the keyring / Credential Manager; read from the QR code or pasted | P0 | ✅ v6 |
| R31 | No secrets in files, logs, command lines or the repo | P0 | ✅ |
| R32 | Settings, keys, data folder and archive survive every update; formats only grow | P0 | ✅ v5 |
| R33 | Windows .exe built by CI, published as a Release with an attestation; signing ready (SignPath) | P1 | ✅ 1.0.1 (signing pending approval) |
| R34 | Self-tests for the collector and the import tool; run on install and in CI | P0 | ✅ |

## 6. Success metrics
- **Latency:** the top bar updates within 5 s of the phone storing a reading.
- **Reliability:**
  - Reconnects by itself after server drops, sleep and network changes.
  - No reading lost from the archive while the PC is on.
  - Gaps over 24 h can be recovered by import.
- **Phone impact:** zero errors on the phone caused by the app (checked against xDrip+'s Errors list).
- **Footprint:** one small Python process. Saving and archiving take milliseconds. Archive months
  load in well under a second.
- **Updates:** no settings, keys or data lost across any release.

## 7. Risks and mitigations
| Risk | Mitigation |
|---|---|
| xDrip+ changes its Cloud Sync protocol | Protocol notes with source references ([PROTOCOL.md](PROTOCOL.md)); a self-test that checks every message we send |
| The phone can't connect (e.g. "Waiting for token" when filters block Firebase) | Documented fix; the status dot and the age of the reading make it visible |
| A mistaken estimate is read as a real reading | Gap values are always labelled "≈ … estimated, no reading" |
| Health data leaks | Local folder in the user's home, keyring for secrets, nothing sent anywhere new, nothing committed |
| An update breaks someone's settings | Add-only settings rule (CLAUDE.md); schema checks; settings backup in `install.sh` |
| An unsigned Windows .exe looks untrustworthy | Build attestation now; SignPath signing once approved |

## 8. Future ideas (not committed)
- Import the archive into the separate `xdrip_cloud_follow` spreadsheet logs (monthly `.ods`).
- Time-in-range and average statistics for the visible period.
- Show the battery levels received in active mode.
- Windows: run the import tool from the settings window.
- Newer GNOME Shell versions (47+), once tested.

## 9. Open questions
- Should "Fetch missed readings" become the default once active mode is on? (For now it stays off
  until the user chooses it.)
- How far back should scrolling go by default when an archive spans years? (No limit today.)
