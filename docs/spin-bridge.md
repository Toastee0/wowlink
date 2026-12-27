# Spin bridge: a stream wheel that sets WowLink goals

A wheel spin becomes a step on the character's current WowLink goal. When the step is done, a result
line tells the stream side to update the wheel and announce it.

```
wheel -> Streamer.bot -> spinlog.txt -> tools/bridge.py -> goal -> /wl sync -> shows in game
wheel <- Streamer.bot <- spinquestresults.txt <- tools/bridge.py <- /wl sync <- step ticked in game
```

**It isn't instant.** WoW only loads and saves addon data on a reload, so the player types `/wl sync`
once to see a new spin and once to report it done. Don't automate the sync. Between syncs the bridge
can't see progress.

With the goal loaders from `wl.py setup`, `/wl read` shows a new spin without a reload. Reporting it done still
takes `/wl sync`.

## Setup (on the PC that plays the game)

1. Python 3.9 or newer, and WowLink 1.6.0 or newer from GitHub: `python tools/wl.py setup`. If the addon came from
   CurseForge, setup uses that copy. When CurseForge updates it, the bridge writes your goals to it again; if the
   bridge isn't running, `python tools/wl.py render` does the same.
2. Log in to each character the wheel can pick and type `/wl sync` once.
3. `python tools/bridge.py` and leave it running. It prints the folder it watches,
   `%LOCALAPPDATA%\WowLink\bridge\` unless you pass `--dir FOLDER`.
4. Try it without the wheel: `python tools/bridge.py spin "Mira Dawnfield" level gain=1`, then `/wl sync`.

## The files

One JSON object per line, UTF-8, append only, each line ended with a newline (a line without one is
treated as still being written). Each file has one writer. Ignore fields you don't know.

### spinlog.txt (Streamer.bot writes)

```json
{"v":1,"id":"6f1c2b9e-0001","time":"2026-12-26T15:00:00Z","character":"Mira Dawnfield","type":"level","gain":2,"label":"Level up"}
```

- `id`: unique per spin, up to 64 letters, digits, `-`, `_` or `.`. A repeated id is ignored.
- `character`: the full name as in game, with the surname.
- `label` (optional): shown in the step's tooltip.
- `type` and its fields:

| type | fields | ticks when |
|---|---|---|
| `level` | `gain` or `target` | the level is reached (`gain` counts from the last synced level) |
| `quest` | `questId`, `name` (optional, shown instead of the number) | the quest is turned in |
| `item` | `itemId`, `count` (default 1), `name` (optional, shown instead of the number) | that many are held |
| `skill` | `skill`, and `gain` or `target` | e.g. `"Fishing"`, 150 (`gain` counts from the last synced skill) |
| `rep` | `faction`, `standing` | e.g. `"Ratchet"`, `"Honored"` |
| `zone` | `zone` | the zone or subzone is entered (name, or uiMapID) |
| `kill` | `count`, `zone` (optional: name or uiMapID) | that many creatures are killed, e.g. 50 in `"Felwood"`. Counts from when the step loads in game: your killing blows, your pet's, and group kills that give you experience |
| `quests` | `count`, `zone` (optional) | that many quests are turned in, e.g. 5 in `"Felwood"` |
| `boss` | `count` (default 1), `boss` (optional: part of its name), `zone` (optional: the dungeon) | that many dungeon or raid bosses are defeated, e.g. `"VanCleef"`, or any 3 in `"Maraudon"`. A few dungeons don't report their bosses to addons: use `manual` there |
| `gather` | `count`, `node` (optional: part of a node's name, or `"mining"` or `"herb"`), `zone` (optional) | that many ore veins or herbs are gathered. A vein counts once |
| `money` | `copper`, or `gain` in copper | that much is held in total (`gain` counts from the last synced money, and spending sets it back) |
| `manual` | `text` | the player clicks the step. Use it for anything the game can't tell |

To call a spin off: `{"v":1,"id":"<the spin's id>","type":"cancel"}`

### spinquestresults.txt (the bridge writes)

```json
{"v":1,"id":"6f1c2b9e-0001","time":"2026-12-26T16:10:00Z","status":"complete","character":"Mira Dawnfield","target":16}
```

| status | meaning |
|---|---|
| `accepted` | written to the goal; shows in game after the next `/wl sync` |
| `queued` | waiting: another spin is active on that character, or the goal already has 12 open steps |
| `progress` | `current` and `target` at the last sync (level, skill, item, money, and everything counted) |
| `complete` | the step is ticked. Sent once per id: celebrate on this one |
| `cancelled` | called off |
| `rejected` | can't be done; `reason` says why (unknown name, already done, over the level cap...) |

## Rules it follows

- One active spin per character; the rest wait their turn.
- The spin goes on the end of the `quest` goal and progress on the other steps is kept. If a coach
  replaces the goal, an unfinished spin is put back.
- A full goal is rewritten without its finished steps to make room. With no goal, it makes one.
- Text from a spin is only ever shown as text: it's cut to length and WoW's markup is removed.
