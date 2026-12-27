# Stream wheel setup: Streamer.bot + WowLink

A wheel spin becomes a step on your in-game WowLink goal. When you finish it, Streamer.bot announces it.

**Status:** the bridge passes its tests. The two Streamer.bot actions compile against Streamer.bot 1.0.7
and worked on sample files, but haven't been run inside Streamer.bot yet.

Do all of this on the PC that plays WoW.

## 1. The addon

1. Install Python 3.9 or newer, then download or clone this repo.
2. In the repo folder run `python tools/wl.py setup`. If you have WowLink from CurseForge (1.6.0 or newer),
   keep it: setup uses that copy.
3. Log in to each character the wheel can pick and type `/wl sync` once.

## 2. The bridge

1. Run `python tools/bridge.py` and leave it open. It prints the folder it watches,
   normally `%LOCALAPPDATA%\WowLink\bridge\`.
2. Send a test spin from a second window, using the character's full name exactly as in game:
   `python tools/bridge.py spin "Mira Dawnfield" manual text="Wheel test: click me"`
3. In game: `/wl sync`, click the step in the tracker, `/wl sync` again.
   `spinquestresults.txt` should now have a `complete` line.

Get this working before you touch Streamer.bot.

## 3. The Streamer.bot actions

For each one: create an action, add an **Execute C# Code** sub-action, paste the file, click **Find Refs**,
then **Compile**. If it complains about `Newtonsoft`, add `Newtonsoft.Json.dll` from the Streamer.bot folder
as a reference.

| Action | File | Trigger |
|---|---|---|
| Wheel spin | [WheelSpin.cs](WheelSpin.cs) | **Test** for now; your wheel later |
| Wheel result | [WheelResult.cs](WheelResult.cs) | **File/Folder Watcher > Changed**, on `spinquestresults.txt` |

- In `WheelSpin.cs`, change `Mira Dawnfield` to your character. With no arguments it sends a harmless test spin.
- `WheelResult.cs` shows a Windows notification. For chat, connect Twitch and set `SendToChat` to `true`.

## 4. Your wheel

Before running **Wheel spin**, set these arguments in the same action:

| Argument | Example |
|---|---|
| `spinCharacter` | `Mira Dawnfield` |
| `spinType` | `level`, `quest`, `item`, `skill`, `rep`, `zone`, `kill`, `quests`, `boss`, `gather`, `money` or `manual` |
| `spinLabel` (optional) | `Gain 2 levels` |
| the type's own fields | `gain` = `2` for `level`; `count` = `50` and `zone` = `Felwood` for `kill`; `boss` = `VanCleef` for `boss`; `text` = `Win a duel` for `manual` |

All the types and fields are in [docs/spin-bridge.md](../docs/spin-bridge.md).

It isn't instant: WoW only loads and saves addon data on a reload, so type `/wl sync` once to see a new
spin and once to report it done.
