"""Full names (alts that share a first name) and the spin bridge, end to end: the real addon files in
Lua 5.1 against harness.py's stubs, SavedVariables written the way WoW does, and the real wl.py and bridge.py.

  python tests/test_bridge.py            (uses a temp WoW dir; never touches the real install)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import lupa.lua51 as lupa

from harness import ADDON, ROOT, STUBS

sys.path.insert(0, str(ROOT / "tools"))
import bridge as B  # noqa: E402
import wl as W  # noqa: E402

LUA_FILES = ("Inbox.lua", "Core.lua", "Tracker.lua", "Nodes.lua", "Chat.lua")


class World:
    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wowlink-bridge-"))
        self.sv = self.tmp / "WTF" / "Account" / "TEST" / "SavedVariables" / "WowLink.lua"
        self.sv.parent.mkdir(parents=True)
        (self.tmp / "Logs").mkdir()
        self.proj, self.box = self.tmp / "proj", self.tmp / "bridge"
        shutil.copytree(ADDON, self.proj / "WowLink")
        (self.proj / "WowLink" / "Inbox.lua").write_text("WowLink_Inbox = {}\n", encoding="utf-8")
        (self.proj / "tools").mkdir()
        for f in ("wl.py", "bridge.py"):
            shutil.copy(ROOT / "tools" / f, self.proj / "tools" / f)
        self.goals = self.proj / "goals"
        self.env = dict(os.environ, WOWLINK_WOW_DIR=str(self.tmp), WOWLINK_SNAPSHOTS=str(self.tmp / "snapshots"),
                        WOWLINK_BRIDGE=str(self.box), PYTHONIOENCODING="utf-8")

    def tool(self, script, *args, ok=True, stdin=None):
        r = subprocess.run([sys.executable, str(self.proj / "tools" / script), *args], capture_output=True, text=True,
                           encoding="utf-8", env=self.env, input=stdin)
        assert (r.returncode == 0) == ok, f"{script} {args}: {r.stdout}{r.stderr}"
        return r.stdout + r.stderr

    def login(self, name, surname, cls, level, before="", saved=True):
        """A play session: load the addon with the saved data and current Inbox.lua."""
        lua = lupa.LuaRuntime(unpack_returned_tuples=True)
        lua.execute(STUBS)
        lua.execute(f'''
          UnitName = function() return "{name}" end
          UnitClass = function() return "{cls}", "{cls.upper()}" end
          GetRealmName = function() return "" end
          GetNormalizedRealmName = function() return nil end
          GetMaxPlayerLevel = function() return 60 end
          STATE.level = {level}''')
        if surname:
            lua.execute(f'''RegionalUniqueNamesEnabled = function() return true end
              UnitNameUnmodified = function() return "{name}", "{surname}" end''')
        if self.sv.exists():
            lua.execute(self.sv.read_text(encoding="utf-8"))
        for f in LUA_FILES:
            lua.execute((self.proj / "WowLink" / f).read_text(encoding="utf-8"))
        g = lua.globals()
        g.FIRE("ADDON_LOADED", "WowLink")
        g.FIRE("PLAYER_LOGIN")
        self.g, self.lua = g, lua
        if saved:
            self.logout()
        return g

    def logout(self):
        self.g.WowLink.Evaluate(self.g.WowLink)
        self.lua.execute("local n = time and time() or 0")
        self.g.WowLink.Snapshot(self.g.WowLink)
        self.sv.write_text(self.g.SERIALIZE("WowLinkDB", self.g.WowLinkDB), encoding="utf-8")

    def spin(self, sid, char, kind, **f):
        self.box.mkdir(exist_ok=True)
        with open(self.box / "spinlog.txt", "a", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps({"v": 1, "id": sid, "character": char, "type": kind, **f}) + "\n")

    def bridge(self):
        """One pass; returns the new results as (id, status, line)."""
        res = self.box / "spinquestresults.txt"
        n = len(res.read_text(encoding="utf-8").splitlines()) if res.exists() else 0
        self.tool("bridge.py", "--once")
        lines = res.read_text(encoding="utf-8").splitlines() if res.exists() else []
        out = [json.loads(x) for x in lines[n:]]
        return [(r["id"], r["status"]) for r in out], out

    def goal(self, key):
        return json.loads((self.goals / f"{key}.json").read_text(encoding="utf-8"))


def goal_json(title, *steps):
    return json.dumps({"title": title, "steps": [s if isinstance(s, dict) else {"text": s} for s in steps]})


def kills():
    """A "kill 50 in Felwood" spin counts by itself in game."""
    w, me = World(), "Mira Dawnfield"
    w.login("Mira", "Dawnfield", "Hunter", 50)
    w.tool("wl.py", "goal", me, "-", stdin=goal_json("Felwood", "Fly there",
                                                     {"text": "Any three", "check": {"kills": 3}}))
    w.spin("k", me, "kill", count=5, zone="Felwood")
    w.spin("none", me, "kill", zone="Felwood")
    assert dict(w.bridge()[0]) == {"k": "accepted", "none": "rejected"}
    assert w.goal(me)["steps"][2]["text"] == "Wheel: Kill 5 creatures in Felwood"

    def play(lua):
        w.login("Mira", "Dawnfield", "Hunter", 50, saved=False)
        w.lua.execute('''
          GetTime = function() return CLOCK end
          CLOCK = 1000
          UnitGUID = function(u) return ({ player = "Player-1-ME", pet = "Pet-0-1-PET", target = TARGET })[u] end
          UnitCreatureType = function() return KIND, KIND == "Critter" and 8 or 1 end
          SERIAL = 0
          local function mob() SERIAL = SERIAL + 1; return "Creature-0-1-1-1-99-" .. SERIAL end
          function BLOW(who, target) FIRE("PARTY_KILL", who or "Player-1-ME", target or mob()) end
          function XP(name) FIRE("CHAT_MSG_COMBAT_XP_GAIN", (name or "Felpaw Wolf") .. " dies, you gain 90 experience. (+45 exp Rested bonus)") end
          function WAIT() CLOCK = CLOCK + 10 end
          STATE.zone = "Felwood"''')
        w.lua.execute(lua)
        g = w.g.WowLink
        got = (g.StepCount(g, g.goal, 2), g.StepCount(g, g.goal, 3))
        w.logout()
        return got

    assert play("BLOW(); XP()") == (1, 1), "one kill, announced twice"
    assert play("XP(); BLOW(); WAIT(); BLOW()") == (3, 3), "either order; the second gave no experience"
    st = w.lua.globals().WowLink.char.goalState.done
    assert st[2] and not st[3], "the step without a zone is done at three"
    assert w.bridge()[0] == [("k", "progress")]
    assert "Wheel: Kill 5 creatures in Felwood (3/5 kills)" in w.tool("wl.py", "status", me)
    # none of these count
    assert play('''
      STATE.zone = "Ashenvale"; BLOW(); XP(); WAIT(); STATE.zone = "Felwood"
      BLOW("Player-1-FRIEND"); WAIT()
      BLOW(nil, "Player-1-ENEMY"); WAIT()
      FIRE("CHAT_MSG_COMBAT_XP_GAIN", "You gain 1600 experience."); WAIT()
      TARGET, KIND = "Creature-0-1-1-1-721-RABBIT", "Critter"; BLOW(nil, TARGET); TARGET, KIND = nil, nil; WAIT()
      issecretvalue = function() return true end; BLOW(); XP(); issecretvalue = nil''')[1] == 3
    # a coach's rewrite moves the step to another goal: the count stays
    w.tool("wl.py", "goal", me, "-", stdin=goal_json("Winterspring", "Fly on"))
    w.bridge()
    w.login("Mira", "Dawnfield", "Hunter", 50, saved=False)
    g = w.g.WowLink
    assert g.goal.title == "Winterspring" and g.StepCount(g, g.goal, 2) == 3, "the spin keeps its count"
    w.lua.execute('''GetTime = function() return 5000 end; STATE.zone = "Felwood"
      UnitGUID = function(u) return u == "pet" and "Pet-0-1-PET" or "Player-1-ME" end
      FIRE("PARTY_KILL", "Pet-0-1-PET", "Creature-0-1-1-1-99-A"); FIRE("PARTY_KILL", "Pet-0-1-PET", "Creature-0-1-1-1-99-B")''')
    assert g.char.goalState.done[2], "two by the pet make five: it ticks itself"
    w.logout()
    assert w.bridge()[0] == [("k", "complete")]
    print("kill counts: ok")


def counts():
    """Quests, bosses and gathering count by themselves too; gains count from the last sync."""
    w, me = World(), "Mira Dawnfield"
    w.login("Mira", "Dawnfield", "Hunter", 50)
    spins = {"q": ("quests", {"count": 2, "zone": "Felwood"}), "b": ("boss", {"boss": "vancleef"}),
             "b3": ("boss", {"count": 2, "zone": "The Deadmines"}), "g": ("gather", {"count": 2, "node": "Iron"}),
             "h": ("gather", {"count": 1, "node": "herb"})}
    texts = {"q": "Turn in 2 quests in Felwood", "b": "Defeat vancleef", "b3": "Defeat 2 dungeon bosses in The Deadmines",
             "g": "Gather 2 Iron nodes", "h": "Gather 1 herb"}
    c = {"snapshot": {"level": 50, "money": 500, "skills": [{"name": "Fishing", "rank": 40}]}}
    for sid, (kind, f) in spins.items():
        step, _ = B.make_step({"id": sid, "type": kind, **f}, c)
        assert step["text"] == "Wheel: " + texts[sid], step
        assert not W.validate({"title": "x", "steps": [step]})
    for kind, f, target in (("money", {"gain": 10000}, 10500), ("skill", {"skill": "fishing", "gain": 5}, 45),
                            ("level", {"gain": 2}, 52)):
        assert B.make_step({"id": "x", "type": kind, **f}, c)[1] == target
    assert B.make_step({"id": "x", "type": "item", "itemId": 5, "name": "Linen"}, c)[0]["text"] == "Wheel: Have 1 Linen"
    for kind, f in (("skill", {"skill": "Mining", "gain": 5}), ("gather", {}), ("boss", {"boss": ""}), ("quests", {"count": 0})):
        try:
            B.make_step({"id": "x", "type": kind, **f}, c)
        except B.Reject:
            continue
        raise AssertionError(f"{kind} {f} should be rejected")
    assert W.validate({"title": "x", "steps": [{"text": "a", "check": {"kills": 1, "quests": 1}}]})
    assert W.validate({"title": "x", "steps": [{"text": "a", "check": {"boss": "x"}}]})

    # all five on one goal, in game
    steps = [B.make_step({"id": s, "type": k, **f}, c)[0] for s, (k, f) in spins.items()]
    w.tool("wl.py", "goal", me, "-", stdin=goal_json("Counts", *steps))
    w.login("Mira", "Dawnfield", "Hunter", 50, saved=False)
    w.lua.execute('''
      NOW, X = 1000000, 0.2
      time = function() return NOW end
      C_Map.GetBestMapForUnit = function() return 1418 end
      C_Map.GetPlayerMapPosition = function() return { GetXY = function() return X, 0.5 end } end
      local n = 0
      function GATHER(node, spell)
        n = n + 1
        FIRE("UNIT_SPELLCAST_SENT", "player", node, "g" .. n, spell); FIRE("UNIT_SPELLCAST_SUCCEEDED", "player", "g" .. n, spell)
      end
      STATE.zone = "Ashenvale"; FIRE("QUEST_TURNED_IN", 1)
      STATE.zone = "Felwood"; FIRE("QUEST_TURNED_IN", 2)
      GATHER("Iron Deposit", 2575); NOW = NOW + 3; GATHER("Iron Deposit", 2575) -- one vein, two swings
      GATHER("Copper Vein", 2575)''')
    g = w.g.WowLink

    def got():
        return [g.StepCount(g, g.goal, i) for i in range(1, 6)]
    assert got() == [1, 0, 0, 1, 0], got()
    w.lua.execute('''
      X = 0.6; GATHER("Iron Deposit", 2575); GATHER("Peacebloom", 2366); FIRE("QUEST_TURNED_IN", 3)
      IsInInstance = function() return true, "party" end
      GetInstanceInfo = function() return "The Deadmines", "party", 1, "Normal", 5, 0, false, 36 end
      STATE.zone = "Ironclad Cove"
      FIRE("ZONE_CHANGED_NEW_AREA")
      FIRE("ENCOUNTER_END", 1, "Rhahk'Zor", 1, 5, 1); FIRE("ENCOUNTER_END", 2, "Edwin VanCleef", 1, 5, 0)''')
    done = g.char.goalState.done
    assert got() == [2, 0, 1, 2, 1] and done[1] and done[4] and done[5] and not done[2], got()
    w.lua.execute('''FIRE("ENCOUNTER_END", 2, "Edwin VanCleef", 1, 5, 1)''')
    assert got() == [2, 1, 2, 2, 1] and all(done[i] for i in range(1, 6)), "a wipe doesn't count, the kill does"
    print("other counts: ok")


def names():
    w = World()
    # an existing player, keyed by first name before surnames were read
    w.login("Toastee", None, "Warrior", 49)
    w.tool("wl.py", "goal", "Toastee", "-", stdin=goal_json("Pirates", "Hats", "Head"))
    w.tool("wl.py", "goal", "Toastee", "-", "--slot", "craft", stdin=goal_json("Steel", "Smelt"))
    w.tool("wl.py", "verdict", "Toastee", "4680", "Vendor: weak")
    g = w.login("Toastee", "Zero", "Warrior", 50)
    assert list(g.WowLinkDB.chars.keys()) == ["Toastee Zero"], "the record moves to the full name"
    assert g.WowLink.goal.title == "Pirates", "a goal still filed under the first name shows"
    out = w.tool("wl.py", "status", "Toastee")
    assert "# Toastee Zero: level 50" in out and "Pirates" in out, out
    assert {p.name for p in w.goals.glob("*.json")} == {"Toastee Zero.json", "Toastee Zero.craft.json"}
    assert (w.proj / "verdicts" / "Toastee Zero.json").exists() and (w.tmp / "snapshots" / "Toastee Zero").is_dir()
    assert '["Toastee Zero"]' in (w.proj / "WowLink" / "Inbox.lua").read_text(encoding="utf-8")
    assert w.login("Toastee", "Zero", "Warrior", 50).WowLink.goal.title == "Pirates", "and under the full name"

    # alts sharing a first name, with a record from before that belongs to the Druid
    w = World()
    w.login("Mira", None, "Druid", 60)
    w.tool("wl.py", "goal", "Mira", "-", stdin=goal_json("Druid things", "Shift"))
    g = w.login("Mira", "Dawnfield", "Shaman", 14)
    assert set(g.WowLinkDB.chars.keys()) == {"Mira", "Mira Dawnfield"}, "the Shaman doesn't take the Druid's record"
    assert g.WowLink.goal is None, "or its goal"
    g = w.login("Mira", "Ashgrove", "Druid", 60)
    assert set(g.WowLinkDB.chars.keys()) == {"Mira Ashgrove", "Mira Dawnfield"}
    assert "ambiguous" in w.tool("wl.py", "goal", "Mira", "-", ok=False, stdin=goal_json("x", "y"))
    assert (w.goals / "Mira.json").exists(), "an ambiguous goal file stays put"
    w.tool("wl.py", "goal", "mira dawnfield", "-", stdin=goal_json("Shaman things", "Totem"))
    assert w.login("Mira", "Dawnfield", "Shaman", 14).WowLink.goal.title == "Shaman things"
    assert w.login("Mira", "Ashgrove", "Druid", 60).WowLink.goal is None
    print("full names: ok")


def bridge():
    w, me = World(), "Mira Dawnfield"
    w.login("Mira", "Ashgrove", "Druid", 60)
    w.login("Mira", "Dawnfield", "Shaman", 14)
    w.tool("wl.py", "goal", me, "-", stdin=goal_json("Barrens", "Zhevra", {"text": "Hit 14", "check": {"level": 14}}, "Raptors"))
    w.login("Mira", "Dawnfield", "Shaman", 14)

    w.spin("a", "mira dawnfield", "level", gain=2, label="Level |cffff0000up|r")
    w.spin("b", me, "manual", text="Win a duel")
    w.spin("bad-name", "Mira Dawnfiel", "level", gain=1)
    w.spin("ambiguous", "Mira", "level", gain=1)
    w.spin("capped", "Mira Ashgrove", "level", gain=1)
    w.spin("odd", me, "dance")
    with open(w.box / "spinlog.txt", "a", encoding="utf-8") as fh:
        fh.write('not json\n{"v":1,"id":"half","character":"Mira Dawnfield","type":"le')
    got, lines = w.bridge()
    st = dict(got)
    assert st["a"] == "accepted" and st["b"] == "queued" and "half" not in st, got
    assert all(st[k] == "rejected" for k in ("bad-name", "ambiguous", "capped", "odd")), got
    assert sum(k.startswith("line-") for k in st) == 1, got
    assert next(r for r in lines if r["id"] == "a")["target"] == 16
    goal = w.goal(me)
    assert goal["title"] == "Barrens" and len(goal["steps"]) == 4 and goal["steps"][3]["wheel"] == "a", goal
    assert goal["steps"][3]["text"] == "Wheel: Reach level 16" and "|" not in goal["steps"][3]["detail"]
    with open(w.box / "spinlog.txt", "a", encoding="utf-8", newline="") as fh:
        fh.write('vel","target":5}\n')
    assert w.bridge()[0] == [("half", "rejected")], "a line counts once it's finished (and 14 is past 5)"
    assert w.bridge()[0] == [], "nothing new, nothing written"

    g = w.login("Mira", "Dawnfield", "Shaman", 15)
    done = g.WowLink.char.goalState.done
    assert done[2] and not done[4], "progress on the other steps is kept"
    got, lines = w.bridge()
    assert got == [("a", "progress")] and lines[0]["current"] == 15, lines

    # a coach replaces the goal: the unfinished spin goes back on
    w.tool("wl.py", "goal", me, "-", stdin=goal_json("Stonetalon", "Fly there"))
    assert w.bridge()[0] == [] and [s.get("wheel") for s in w.goal(me)["steps"]] == [None, "a"]

    g = w.login("Mira", "Dawnfield", "Shaman", 16)
    assert g.WowLink.goal.title == "Stonetalon" and g.WowLink.char.goalState.done[2], "it ticks itself"
    got, _ = w.bridge()
    assert got == [("a", "complete"), ("b", "accepted")], got
    assert w.bridge()[0] == [], "complete is reported once"
    (w.box / "bridge-state.json").unlink()
    got, _ = w.bridge()
    assert ("a", "complete") not in got and "a" not in dict(got), "even if the state file is lost"
    w.login("Mira", "Dawnfield", "Shaman", 16, saved=False)
    n = next(i for i, s in enumerate(w.goal(me)["steps"], 1) if s.get("wheel") == "b")
    w.g.WowLink.ToggleStep(w.g.WowLink, n)
    w.logout()
    assert w.bridge()[0] == [("b", "complete")], "a clicked step counts"

    # a new spin must not inherit an old tick
    w.spin("c", me, "manual", text="Fish up a boot")
    assert w.bridge()[0] == [("c", "accepted")]
    w.login("Mira", "Dawnfield", "Shaman", 16)
    assert w.bridge()[0] == [], "not done yet"
    with open(w.box / "spinlog.txt", "a", encoding="utf-8", newline="") as fh:
        fh.write('{"v":1,"id":"c","type":"cancel"}\n')
    st = dict(w.bridge()[0])
    assert st["c"] == "cancelled" and not any(s.get("wheel") == "c" for s in w.goal(me)["steps"]), st

    # a full goal: finished steps make room, 12 open ones don't
    w.tool("wl.py", "goal", me, "-", stdin=goal_json("Full", *[f"Step {i}" for i in range(12)]))
    w.spin("d", me, "money", copper=20000)
    assert w.bridge()[0] == [("d", "queued")]
    w.login("Mira", "Dawnfield", "Shaman", 16, saved=False)
    w.g.WowLink.ToggleStep(w.g.WowLink, 1)
    w.logout()
    assert w.bridge()[0] == [("d", "accepted")]
    goal = w.goal(me)
    assert len(goal["steps"]) == 12 and goal["steps"][0]["text"] == "Step 1" and goal["steps"][-1]["wheel"] == "d"
    g = w.login("Mira", "Dawnfield", "Shaman", 16)
    assert not any(g.WowLink.char.goalState.done[i] for i in range(1, 13)), "the open steps are still open"

    # a character with no goal gets one, and the test-spin command works
    w.tool("bridge.py", "spin", "Mira Ashgrove", "skill", "skill=Fishing", "target=300", "label=Fish")
    got, _ = w.bridge()
    assert [s for _, s in got] == ["accepted"] and w.goal("Mira Ashgrove")["title"] == "Legacy Project Wheel"
    assert "accepted: Mira Ashgrove: Wheel: Fishing to 300" in w.tool("bridge.py", "status")
    w.tool("wl.py", "check")

    # installed from CurseForge: a copy of the addon in the game folder, whose updates bring an empty Inbox.lua
    game = w.tmp / "Interface" / "AddOns" / "WowLink"
    shutil.copytree(ADDON, game)
    empty = "WowLink_Inbox = {\n}\n\nWowLink_Items = {\n}\n"
    (game / "Inbox.lua").write_text(empty, encoding="utf-8")
    assert w.bridge()[0] == [], "nothing new to report"
    text = (game / "Inbox.lua").read_text(encoding="utf-8")
    assert "Wheel: Fishing to 300" in text, "the bridge puts the goals back after an addon update"
    w.bridge()
    assert (game / "Inbox.lua").read_text(encoding="utf-8") == text, "and then leaves it alone"
    print("spin bridge: ok")


if __name__ == "__main__":
    names()
    bridge()
    kills()
    counts()
    print("ALL OK")
