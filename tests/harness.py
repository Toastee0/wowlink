"""Smoke test: run the real addon files in Lua 5.1 (lupa) against a stubbed WoW API,
then write SavedVariables the way WoW does and read them back with wl.py.

  python tests/harness.py            (uses a temp WoW dir; never touches the real install)
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import lupa.lua51 as lupa

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "WowLink"

STUBS = r"""
local calls = {}
_G.CALLS = calls
local function mock(name)
  local o = { _name = name, _shown = false, _scripts = {} }
  return setmetatable(o, { __index = function(t, k)
    return function(self, ...) calls[#calls+1] = (name or "?") .. ":" .. k; return nil end
  end })
end
local function frame(name)
  local f = mock(name or "frame")
  f.SetScript = function(self, k, fn) self._scripts[k] = fn end
  f.HookScript = f.SetScript
  f.RegisterEvent = function(self, e) EVENTS[e] = self end
  f.UnregisterEvent = function(self, e) if EVENTS[e] == self then EVENTS[e] = nil end end
  f.Show = function(self) self._shown = true end
  f.Hide = function(self) self._shown = false end
  f.IsShown = function(self) return self._shown end
  f.GetPoint = function() return "RIGHT", nil, "RIGHT", -60, 60 end
  f.CreateTexture = function() return mock("tex") end
  f.SetText = function(self, t) self.text = t end
  f.GetText = function(self) return self.text or "" end
  f.CreateFontString = function()
    local fs = mock("fs")
    fs.SetText = function(self, t) self.text = t end
    fs.GetStringHeight = function(self) return 12 end
    fs.GetStringWidth = function(self) return 30 end
    return fs
  end
  if name then _G[name] = f end
  return f
end
EVENTS = {}
UISpecialFrames = {}
tinsert = table.insert
ChatFontNormal = {}
GetBuildInfo = function() return "1.60.1", "71139", "Nov 1 2026", 16001 end
date = os.date
CreateFrame = function(_, name) return frame(name) end
UIParent = frame("UIParent")
GameTooltip = frame("GameTooltip")
GameTooltip_Hide = function() end
DEFAULT_CHAT_FRAME = { AddMessage = function(_, m) print("[chat] " .. m) end }
C_Timer = { After = function(_, fn) fn() end, NewTicker = function() end }
SOUNDKIT = {}
PlaySound = function() end
time = os.time
wipe = function(t) for k in pairs(t) do t[k] = nil end return t end
GetCoinText = function(c) return c .. "c" end

STATE = { level = 12, money = 5000, zone = "Westfall", completed = { [64] = true }, log = { 65, 12 }, items = { [2589] = 4 } }
UnitName = function() return "Testchar" end
GetRealmName = function() return "Realm" end
GetNormalizedRealmName = function() return "Realm" end
UnitLevel = function() return STATE.level end
UnitClass = function() return "Priest", "PRIEST" end
UnitRace = function() return "Human", "Human" end
UnitSex = function() return 2 end
UnitXP = function() return 3000 end
UnitXPMax = function() return 8800 end
GetXPExhaustion = function() return 1200 end
GetMoney = function() return STATE.money end
GetZoneText = function() return STATE.zone end
GetSubZoneText = function() return "Sentinel Hill" end
GetMinimapZoneText = function() return "Sentinel Hill" end
GetBindLocation = function() return "Sentinel Hill" end
UnitCharacterPoints = function() return 1 end
UnitIsDeadOrGhost = function() return false end
IsInGroup = function() return false end
InCombatLockdown = function() return false end
ReloadUI = function() RELOADED = true end
GetInventoryItemLink = function(_, slot)
  if slot == 6 then return "|cffffffff|Hitem:4680:0|h[Cracked Leather Belt]|h|r" end
  if slot == 31 then return "|cffffffff|Hitem:4245:0|h[Small Silk Pack]|h|r" end
end
GetInventoryItemID = function(_, slot) if slot == 6 then return 4680 end end
C_Item = {
  GetItemCount = function(id) return STATE.items[id] or 0 end,
  IsBound = function(loc) return false end,
  GetItemInfo = function(link)
    if type(link) == "number" then link = "|Hitem:" .. link .. "::|h[?]|h" end
    local id = tonumber(link:match("item:(%d+)"))
    if id == 4680 then return "Cracked Leather Belt", link, 1, 8, 3, "Armor", "Leather", 1, "INVTYPE_WAIST" end
    if id == 6087 then return "Chausses of Westfall", link, 2, 21, 16, "Armor", "Leather", 1, "INVTYPE_LEGS", 0, 1234, 4, 2, 2 end
    if id == 2589 then return "Linen Cloth", link, 1, 5, 0, "Trade Goods", "Cloth", 20, "" end
  end,
  GetItemStats = function(link)
    if link:find("6087") then return { ITEM_MOD_AGILITY_SHORT = 5, ITEM_MOD_STAMINA_SHORT = 4, RESISTANCE0_NAME = 74 } end
    return {}
  end,
}
C_SkillInfo = {
  GetNumSkillLines = function() return 4 end,
  GetSkillLineInfo = function(i)
    if i == 1 then return "Weapon Skills", true end
    if i == 2 then return "Axes", false, nil, 74, 0, 0, 80 end
    if i == 3 then return "Professions", true end
    return "Blacksmithing", false, nil, 157, 0, 0, 225
  end,
}
C_TooltipInfo = {
  GetHyperlink = function(link)
    if link:find("6087") then
      return { lines = {
        { leftText = "Chausses of Westfall" }, { leftText = "74 Armor" }, { leftText = "22 Block" },
        { leftText = "|cff00ff00Chance on hit: Wounds the target for 60 damage over 30 sec.|r" },
        { leftText = "Use: Reduces your fall speed for 10 sec. (30 |4Min:Min; Cooldown)" },
        { leftText = "Sell Price: 12s 34c" },
      } }
    end
    return { lines = {} }
  end,
}
C_Container = {
  GetContainerNumSlots = function(bag) if bag == 0 then return 2 elseif bag == -1 then return 1 elseif bag == 1 then return 10 end return 0 end,
  GetContainerNumFreeSlots = function(bag) if bag == 1 then return 10, 0 end return 0, 0 end,
  ContainerIDToInventoryID = function(bag) return 30 + bag end,
  GetContainerItemInfo = function(bag, slot)
    if slot == 1 and bag ~= 1 then return { itemID = 2589, stackCount = STATE.items[2589], hyperlink = "|cffffffff|Hitem:2589::|h[Linen Cloth]|h|r" } end
    if slot == 2 and bag == 0 then return { itemID = 6087, stackCount = 1, hyperlink = "|cff1eff00|Hitem:6087::|h[Chausses of Westfall]|h|r" } end
  end,
}
C_QuestLog = {
  IsQuestFlaggedCompleted = function(id) return STATE.completed[id] or false end,
  GetAllCompletedQuestIDs = function() local t = {} for id in pairs(STATE.completed) do t[#t+1] = id end return t end,
  GetNumQuestLogEntries = function() return #STATE.log + 1 end,
  GetInfo = function(i)
    if i == 1 then return { isHeader = true, title = "Westfall" } end
    local id = STATE.log[i - 1]
    return { questID = id, title = "Quest " .. id, level = 12, isHeader = false }
  end,
  IsComplete = function(id) return id == 12 end,
  GetQuestObjectives = function(id) return { { text = "Defias Trapper slain: 7/15", finished = false } } end,
  GetTitleForQuestID = function(id) return "Quest " .. id end,
}
C_Map = {
  GetBestMapForUnit = function() return 1436 end,
  GetPlayerMapPosition = function() return { GetXY = function() return 0.5612, 0.4721 end } end,
  GetMapInfo = function(id) if id == 1436 then return { name = "Westfall", parentMapID = 1415, mapType = 3 } end return { name = "Eastern Kingdoms", mapType = 2 } end,
  SetUserWaypoint = function(p) WAYPOINT = p end,
  GetUserWaypoint = function() return WAYPOINT end,
  ClearUserWaypoint = function() WAYPOINT = nil end,
  CanSetUserWaypointOnMap = function() return true end,
  -- flight map 1463 -> world coords -> continent 1415 -> zone 1435 (Swamp of Sorrows)
  GetWorldPosFromMapPos = function(map, v) if map == 1463 then return 0, { x = v.x * 1000, y = v.y * 1000 } end end,
  GetMapPosFromWorldPos = function(inst, w, override)
    if override == 1435 then return 1435, { x = 0.5, y = 0.625 } end
    return 1415, { x = w.x / 1000, y = w.y / 1000 }
  end,
  GetMapInfoAtPosition = function(map, x, y) if map == 1415 then return { mapID = 1435, name = "Swamp of Sorrows" } end end,
}
ItemLocation = { CreateFromBagAndSlot = function(_, bag, slot) return { bag = bag, slot = slot } end }
UiMapPoint = { CreateFromCoordinates = function(m, x, y) return { uiMapID = m, position = { x = x, y = y } } end }
C_SuperTrack = { SetSuperTrackedUserWaypoint = function() end }
TAXI = { { "Booty Bay, Stranglethorn", "REACHABLE" }, { "Grom'gol, Stranglethorn", "CURRENT" }, { "Stonard, Swamp of Sorrows", "NONE" } }
NumTaxiNodes = function() return #TAXI end
TaxiNodeName = function(i) return TAXI[i][1] end
TaxiNodeGetType = function(i) return TAXI[i][2] end
TaxiNodePosition = function(i) return 0.1 * i, 0.2 * i end
GetTaxiMapID = function() return 1463 end  -- Forever's flight-map-only map
IsInGuild = function() return true end
GetGuildInfo = function() return "Pink Devilsaurs", "Officer", 1 end
GUILD = { { "Sakkra-", "Member", 3, 28, "Paladin", "Tirisfal Glades", "BS/Mining", "", true },
          { "Shot", "Member", 3, 31, "Rogue", "Orgrimmar", "", "", false } }
GetNumGuildMembers = function() return #GUILD, 1 end
GetGuildRosterInfo = function(i) return unpack(GUILD[i]) end
GetGuildRosterLastOnline = function(i) return 0, 0, 2, 5 end
C_GuildInfo = { GuildRoster = function() GUILD_REQUESTED = true end }
GetNumTalentTabs = function() return 2 end
GetTalentTabInfo = function(t) return 161 + t, ({ "Arms", "Fury" })[t], "desc", "Interface/Icons/x", 0 end
GetNumTalents = function(t) return 2 end
GetTalentInfo = function(t, i) if t == 1 then return ({ "Deep Wounds", "Deflection" })[i], 1, i, 1, ({ 3, 0 })[i], ({ 3, 5 })[i] end
  return "Cruelty", 1, 1, i, 0, 5 end
CreateVector2D = function(x, y) return { x = x, y = y } end
Auctionator = { API = { v1 = {
  GetAuctionPriceByItemLink = function(caller, link) assert(caller == "WowLink"); if link:find("item:6087") then return 15000 end end,
  GetAuctionPriceByItemID = function(caller, id) if id == 2589 then return 35 end end,
  GetAuctionAgeByItemID = function(caller, id) if id == 6087 then return 2 end return 0 end } } }
LoggingChat = function(on) CHATLOG = on end
LoggingCombat = function(on) COMBATLOG = on end
SlashCmdList = {}
TooltipDataProcessor = { AddTooltipPostCall = function(_, fn) TOOLTIP_FN = fn end }
Enum = { TooltipDataType = { Item = 0 } }

function FIRE(e, ...) local f = EVENTS[e]; if f then f._scripts.OnEvent(f, e, ...) end end

-- WoW-style SavedVariables writer
function SERIALIZE(name, v)
  local out = {}
  local function w(s) out[#out+1] = s end
  local function val(x, ind)
    local t = type(x)
    if t == "table" then
      w("{\n")
      local n = #x
      for i = 1, n do w(ind .. "\t"); val(x[i], ind .. "\t"); w(", -- [" .. i .. "]\n") end
      for k, v in pairs(x) do
        if not (type(k) == "number" and k >= 1 and k <= n and k % 1 == 0) then
          w(ind .. "\t[" .. (type(k) == "string" and string.format("%q", k) or tostring(k)) .. "] = ")
          val(v, ind .. "\t"); w(",\n")
        end
      end
      w(ind .. "}")
    elseif t == "string" then w((string.format("%q", x):gsub("\\\n", "\\n")))
    else w(tostring(x)) end
  end
  w(name .. " = "); val(v, ""); w("\n")
  return table.concat(out)
end
"""


def run(cmd, env):
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "wl.py")] + cmd, capture_output=True, text=True,
                       encoding="utf-8", env=env)
    print(f"\n$ wl.py {' '.join(cmd)}\n{r.stdout}{r.stderr}")
    if r.returncode:
        raise SystemExit(f"wl.py {cmd[0]} failed")
    return r.stdout


def test_loaders():
    """/wl read: a goal written during play shows without a reload."""
    tmp = Path(tempfile.mkdtemp(prefix="wowlink-load-"))
    proj, flavor = tmp / "proj", tmp / "_retail_"
    (proj / "tools").mkdir(parents=True)
    (proj / "WowLink").mkdir()
    for f in ADDON.glob("*"):
        if f.name != "Inbox.lua":
            (proj / "WowLink" / f.name).write_bytes(f.read_bytes())
    (proj / "WowLink" / "Inbox.lua").write_text("WowLink_Inbox = {}\n", encoding="utf-8")
    (proj / "tools" / "wl.py").write_bytes((ROOT / "tools" / "wl.py").read_bytes())
    addons = flavor / "Interface" / "AddOns"
    addons.mkdir(parents=True)
    env = dict(os.environ, WOWLINK_WOW_DIR=str(flavor), PYTHONIOENCODING="utf-8")

    def wl(cmd, data=None):
        r = subprocess.run([sys.executable, str(proj / "tools" / "wl.py")] + cmd, input=data, capture_output=True,
                           text=True, encoding="utf-8", env=env)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout

    def goal(title, *more):
        return wl(["goal", "Testchar-Realm", "-", *more], json.dumps({"title": title, "steps": [{"text": "Go"}]}))

    def session():
        lua = lupa.LuaRuntime(unpack_returned_tuples=True)
        lua.execute(STUBS)
        g = lua.globals()
        g.READ = lambda name: (addons / name / "Inbox.lua").read_text(encoding="utf-8")
        g.EXISTS = lambda name: (addons / name / f"{name}.toc").exists()
        lua.execute("""
          LOADED, PRINTED = {}, {}
          C_AddOns = { IsAddOnLoaded = function(n) return LOADED[n] or false end,
            GetAddOnInfo = function(n) if EXISTS(n) then return n, n, "", true, "DEMAND_LOADED" end return n, nil, nil, false, "MISSING" end,
            LoadAddOn = function(n) if LOADED[n] then return true end
              if DISABLED then return nil, "DISABLED" end
              LOADED[n] = true; assert(loadstring(READ(n)))(); return true end }
          DEFAULT_CHAT_FRAME = { AddMessage = function(_, m) PRINTED[#PRINTED + 1] = m end }
          print = function(m) PRINTED[#PRINTED + 1] = tostring(m) end
        """)
        for name in ("Inbox.lua", "Core.lua", "Tracker.lua", "Nodes.lua", "Chat.lua"):
            lua.execute((proj / "WowLink" / name).read_text(encoding="utf-8"))
        g.FIRE("ADDON_LOADED", "WowLink")
        g.FIRE("PLAYER_LOGIN")
        return lua, g

    def last(g):
        return g.PRINTED[len(list(g.PRINTED.values()))]

    # without loaders: says so, and the goal command still asks for a sync
    assert "/wl sync" in goal("Before setup")
    lua, g = session()
    g.SlashCmdList.WOWLINK("read")
    assert "isn't set up" in last(g), last(g)

    wl(["setup", str(tmp), "--copy"])
    assert len(list(addons.glob("WowLink_Goal*"))) == 10
    assert "LoadOnDemand: 1" in (addons / "WowLink_Goal01" / "WowLink_Goal01.toc").read_text(encoding="utf-8")
    proj_inbox, installed = proj / "WowLink" / "Inbox.lua", addons / "WowLink" / "Inbox.lua"
    proj_inbox.write_bytes(installed.read_bytes())
    lua, g = session()
    W, title = g.WowLink, lambda: g.WowLink.goal.title
    assert title() == "Before setup"
    g.SlashCmdList.WOWLINK("read")
    assert title() == "Before setup" and "No newer goal" in last(g), last(g)
    assert "/wl read" in goal("During play")
    assert title() == "Before setup"
    lua.execute("DISABLED = true")
    g.SlashCmdList.WOWLINK("read")
    assert title() == "Before setup" and "DISABLED" in last(g), last(g)
    lua.execute("DISABLED = nil")
    g.SlashCmdList.WOWLINK("read")
    assert title() == "During play" and "8 more" in last(g), last(g)
    wl(["verdict", "Testchar-Realm", "4680", "Vendor: junk"])
    goal("Mithril", "--slot", "craft")
    g.SlashCmdList.WOWLINK("read")
    g.SlashCmdList.WOWLINK("mode craft")
    assert title() == "Mithril" and g.WowLink_Items["Testchar-Realm"][4680] == "Vendor: junk"
    for i in range(7):
        goal(f"Round {i}")
        g.SlashCmdList.WOWLINK("read")
    g.SlashCmdList.WOWLINK("mode quest")
    assert title() == "Round 6"
    goal("One too many")
    g.SlashCmdList.WOWLINKREAD("")
    assert title() == "Round 6" and "has been used" in last(g), last(g)
    lua.execute("ReloadUI = function() RELOADED = true end")
    g.SlashCmdList.WOWLINKSYNC("back in town")
    assert g.RELOADED and "back in town" in [n.text for n in g.WowLinkDB.chars["Testchar-Realm"].notes.values()]
    print("goal loaders: ok")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="wowlink-test-"))
    sv_dir = tmp / "WTF" / "Account" / "TEST" / "SavedVariables"
    sv_dir.mkdir(parents=True)
    (tmp / "Logs").mkdir()
    env = dict(os.environ, WOWLINK_WOW_DIR=str(tmp), WOWLINK_SNAPSHOTS=str(tmp / "snapshots"), PYTHONIOENCODING="utf-8")

    # Goal written through wl.py (with a temp project copy so real goals/ stays untouched)
    proj = tmp / "proj"
    (proj / "tools").mkdir(parents=True)
    (proj / "WowLink").mkdir()
    for f in ADDON.glob("*"):
        (proj / "WowLink" / f.name).write_bytes(f.read_bytes())
    (proj / "tools" / "wl.py").write_bytes((ROOT / "tools" / "wl.py").read_bytes())
    global run_wl

    def run_wl(cmd):
        r = subprocess.run([sys.executable, str(proj / "tools" / "wl.py")] + cmd, capture_output=True, text=True,
                           encoding="utf-8", env=env)
        print(f"\n$ wl.py {' '.join(cmd)}\n{r.stdout}{r.stderr}")
        if r.returncode:
            raise SystemExit(f"wl.py {cmd[0]} failed")
        return r.stdout

    goal = {
        "title": "Finish Westfall to level 14",
        "summary": "Clear the Defias quests around Sentinel Hill before heading to Redridge.",
        "steps": [
            {"text": "Pick up 'The Defias Brotherhood'", "check": {"questInLog": 65}},
            {"text": "Collect 10 Linen Cloth", "check": {"item": 2589, "count": 10}},
            {"text": "Turn in quest 12", "check": {"quest": 12},
             "waypoint": {"map": 1436, "x": 56.3, "y": 47.5, "label": "Gryan Stoutmantle"}},
            {"text": "Reach level 14", "check": {"level": 14}},
            {"text": "Train new spells in Stormwind — Cathedral"},
        ],
        "tips": ["Linen drops from Defias Trappers."],
    }
    bad = subprocess.run([sys.executable, str(proj / "tools" / "wl.py"), "goal", "Testchar-Realm", "-"],
                         input=json.dumps({"title": "x", "steps": [{"txt": "typo"}]}), capture_output=True,
                         text=True, env=env)
    assert bad.returncode != 0 and "unknown key 'txt'" in bad.stderr, bad.stderr
    print("validation rejects bad goal: ok")
    (tmp / "goal.json").write_text(json.dumps(goal), encoding="utf-8")
    run_wl(["goal", "Testchar-Realm", str(tmp / "goal.json")])
    run_wl(["verdict", "Testchar-Realm", "6087", "Upgrade: replaces nothing, equip over your empty legs"])
    run_wl(["check"])
    # a chat AI's whole reply, with the goal in a fenced block plus verdicts; revises in place
    reply = ("Sounds good! Here's your goal:\n\n```json\n" + json.dumps({**goal, "verdicts": {"4680": "Vendor: weaker than your drops"}})
             + "\n```\nGood luck!")
    (tmp / "reply.txt").write_text(reply, encoding="utf-8")
    out = run_wl(["goal", "Testchar-Realm", str(tmp / "reply.txt"), "--keep-id"])
    assert "Goal #1" in out and "1 item verdict" in out

    # --- session 1 in the game
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(STUBS)
    g = lua.globals()
    for name in ("Inbox.lua", "Core.lua", "Tracker.lua", "Nodes.lua", "Chat.lua"):
        lua.execute((proj / "WowLink" / name).read_text(encoding="utf-8"))
    g.FIRE("ADDON_LOADED", "WowLink")
    g.FIRE("PLAYER_LOGIN")
    assert g.GUILD_REQUESTED, "roster requested on login"
    st = g.WowLinkDB.chars["Testchar-Realm"].goalState
    assert st.done[1] and not st.done[2], "step 1 should auto-tick (quest 65 in log)"
    assert g.CHATLOG and g.COMBATLOG, "logging should be on by default"
    assert g.WowLinkTracker._shown, "tracker should show"

    g.STATE["items"][2589] = 10
    g.FIRE("BAG_UPDATE_DELAYED")
    assert st.done[2], "step 2 should tick at 10 linen"
    assert g.WAYPOINT and abs(g.WAYPOINT.position.x - 0.563) < 1e-6, "waypoint for step 3 should be set"
    g.STATE.completed[12] = True
    g.FIRE("QUEST_TURNED_IN", 12, 0, 0)
    assert st.done[3]
    g.WowLink.ToggleStep(g.WowLink, 3)  # player unticks: must stay unticked
    assert st.done[3] is False
    g.FIRE("QUEST_LOG_UPDATE")
    assert st.done[3] is False, "auto-check must not re-tick a step the player unticked"
    g.WowLink.ToggleStep(g.WowLink, 3)
    g.FIRE("CHAT_MSG_LOOT", "You receive loot: |cff1eff00|Hitem:6087::::::::14:::::|h[Chausses of Westfall]|h|r.")
    g.FIRE("CHAT_MSG_LOOT", "Bob receives loot: |cff1eff00|Hitem:6087::|h[Chausses of Westfall]|h|r.")
    assert len(g.WowLinkDB.chars["Testchar-Realm"].loot) == 1, "only own loot recorded"
    # reputation: read, kept when its header is collapsed, and usable as a step check
    lua.execute("""
      BBREP = 8804
      local list = { { name = "Steamwheedle Cartel", isHeader = true },
        { name = "Booty Bay", factionID = 21, reaction = 5, currentReactionThreshold = 3000, nextReactionThreshold = 9000 } }
      C_Reputation = {
        GetNumFactions = function() return COLLAPSED and 1 or 2 end,
        GetFactionDataByIndex = function(i) list[2].currentStanding = BBREP; list[2].reaction = BBREP >= 9000 and 6 or 5; return list[i] end,
      }
    """)
    wr = g.WowLink
    wr.Snapshot(wr)
    rp = wr.char.snapshot.reps[1]
    assert rp.name == "Booty Bay" and rp.standing == 5 and rp.cur == 5804 and rp.max == 6000 and rp.cat == "Steamwheedle Cartel"
    chk = lua.table(rep="Booty Bay", standing="Honored")
    assert not wr.CheckMet(wr, chk) and wr.CheckMet(wr, lua.table(rep="booty bay", standing="friendly"))
    lua.execute("BBREP = 9054")
    assert wr.CheckMet(wr, chk), "rep check ticks at the new standing"
    lua.execute("COLLAPSED = true")
    wr.Snapshot(wr)
    assert wr.char.snapshot.reps[1].cur == 5804, "a collapsed header keeps the last values"
    lua.execute("C_Reputation, COLLAPSED = nil, nil")
    g.FIRE("CHAT_MSG_SKILL", "Your skill in Axes has increased to 74.")
    g.FIRE("CHAT_MSG_SKILL", "Your skill in Axes has increased to 75.")
    g.FIRE("CHAT_MSG_SKILL", "Something unrelated happened.")
    assert g.WowLinkDB.chars["Testchar-Realm"].skillUps["Axes"].rank == 75
    g.SlashCmdList.WOWLINK("note stuck finding the Defias hideout")
    tt = g.GameTooltip
    lines = []
    tt.AddLine = lambda self, t, *a: lines.append(t)
    g.TOOLTIP_FN(tt, lua.table(id=6087))
    assert lines and lines[0].startswith("Coach: Upgrade"), lines
    # recommended gear sets: tooltip line, and /wl gear reports worn and missing pieces
    lua.execute('WowLink_Loadouts = { Testchar = { Spellpower = { Waist = 4680, Legs = 6087 } } }')
    lines.clear()
    g.TOOLTIP_FN(tt, lua.table(id=4680))
    assert "Gear set: Spellpower (Waist)" in lines, lines
    chat = []
    _print = g.DEFAULT_CHAT_FRAME.AddMessage
    g.DEFAULT_CHAT_FRAME.AddMessage = lambda self, m: chat.append(m)
    g.SlashCmdList.WOWLINK("gear")
    g.DEFAULT_CHAT_FRAME.AddMessage = _print
    text = "\n".join(chat)
    assert "1/2 worn" in text and "Legs: Chausses of Westfall" in text, text
    # a random-suffix entry matches only the named item
    lua.execute('WowLink_Loadouts = { Testchar = { Spellpower = { Waist = { id = 4680, name = "Cracked Leather Belt of Magic" } } } }')
    chat.clear()
    g.DEFAULT_CHAT_FRAME.AddMessage = lambda self, m: chat.append(m)
    g.SlashCmdList.WOWLINK("gear")
    g.DEFAULT_CHAT_FRAME.AddMessage = _print
    assert "0/1 worn" in "\n".join(chat), chat
    lua.execute('WowLink_Loadouts = nil')
    g.STATE.level = 14
    g.FIRE("PLAYER_LEVEL_UP", 14)

    # --- chat-AI path: /wl copy builds a report, /wl paste loads a reply, no files involved
    g.SlashCmdList.WOWLINK("copy")
    report = g.WowLinkTextWindow.edit.text
    assert "You are my World of Warcraft coach" in report and "=== WOWLINK REPORT ===" in report
    assert "Chausses of Westfall #6087" in report and "Agility 5" in report and "|" not in report, report[-800:]
    assert "Chance on hit: Wounds the target" in report, report[-800:]
    assert "Classic-era rules" in report
    assert "Chausses of Westfall #6087 (Leather LEGS, ilvl 21, req 16) [Bind on Equip, tradeable] [vendor 12s 34c] [AH ~1g 50s, seen 2d ago]" in report, report
    assert "Linen Cloth x4 (AH ~35c each)" in report or "Linen Cloth x10 (AH ~35c each)" in report, report
    assert "Bank: not seen yet" in report
    assert g.WowLinkDB.chars["Testchar-Realm"].bank is None, "bank must not be read while closed"
    g.FIRE("BANKFRAME_OPENED")
    g.FIRE("BANKFRAME_CLOSED")
    g.WowLink.char.exportedOnce = False
    g.SlashCmdList.WOWLINK("copy")
    report = g.WowLinkTextWindow.edit.text
    assert "Other items in bank (as of" in report and "Linen Cloth x10" in report, report[-600:]
    assert "Talents:\n- Arms 3: Deep Wounds 3/3\n- Fury 0\n" in report, report
    wl_ = g.WowLink
    assert not wl_.CheckMet(wl_, lua.table(flight="stonard"))
    g.FIRE("TAXIMAP_OPENED")
    fl = wl_.char.flight["Eastern Kingdoms"]
    assert len(fl.known) == 2 and fl.unknown[1] == "Stonard, Swamp of Sorrows"
    g.TAXI[3][2] = "REACHABLE"  # talked to Stonard's flight master
    g.FIRE("TAXIMAP_OPENED")
    assert wl_.CheckMet(wl_, lua.table(flight="stonard")), "flight check ticks once learned"
    wp = wl_.StepWaypoint(wl_, lua.table(text="Learn Stonard", check=lua.table(flight="stonard")))
    assert wp and wp.map == 1435 and abs(wp.x - 50) < 1e-9 and abs(wp.y - 62.5) < 1e-9, "flight master converted to its zone map"
    assert wp.label == "Stonard, Swamp of Sorrows (flight master)"
    assert wl_.StepWaypoint(wl_, lua.table(text="x", check=lua.table(flight="nowhere"))) is None
    assert "Learned flight path: Stonard, Swamp of Sorrows" in wl_.char.journal[len(wl_.char.journal)].e
    # profession window (classic API): recipes with reagents and skill-up color
    lua.execute("""
      GetTradeSkillLine = function() return "Blacksmithing", 157, 225 end
      local R = { { "Weapons", "header" }, { "Green Iron Helm", "medium", 1 }, { "Copper Bracers", "trivial", 0 } }
      GetNumTradeSkills = function() return #R end
      GetTradeSkillInfo = function(i) return R[i][1], R[i][2], R[i][3] end
      GetTradeSkillItemLink = function(i) return "|Hitem:3836:0|h[x]|h" end
      GetTradeSkillNumReagents = function(i) return 2 end
      GetTradeSkillReagentInfo = function(i, j) if j == 1 then return "Iron Bar", nil, 12, 17 end return "Citrine", nil, 1, 1 end
      GetTradeSkillReagentItemLink = function(i, j) return j == 1 and "|Hitem:3575:0|h[Iron Bar]|h" or "|Hitem:3864:0|h[Citrine]|h" end
      GetTradeSkillNumMade = function(i) return i == 3 and 2 or 1, i == 3 and 2 or 1 end
      local byID = Auctionator.API.v1.GetAuctionPriceByItemID
      Auctionator.API.v1.GetAuctionPriceByItemID = function(c, id)
        return ({ [3836] = 50000, [3575] = 300, [3864] = 1300 })[id] or byID(c, id) end
    """)
    g.FIRE("TRADE_SKILL_SHOW")
    assert g.WowLinkDB.prices[3836].p == 50000 and g.WowLinkDB.prices[3575].p == 300, "price book filled from recipes"
    rb = wl_.char.recipes["Blacksmithing"]
    assert rb.rank == 157 and len(rb.list) == 2, "headers skipped"
    helm = rb.list[1]
    assert helm.name == "Green Iron Helm" and helm.diff == "yellow" and helm.id == 3836 and helm.n == 1
    assert helm.reagents[2].name == "Citrine" and helm.reagents[2].id == 3864 and helm.reagents[1].count == 12
    assert rb.list[2].diff == "gray" and rb.list[2].made == 2 and helm.made is None
    g.SlashCmdList.WOWLINK("copy")
    assert "Flight paths on Eastern Kingdoms (as of" in g.WowLinkTextWindow.edit.text
    g.SlashCmdList.WOWLINK("copy")
    assert "=== WOWLINK UPDATE ===" in g.WowLinkTextWindow.edit.text, "second copy defaults to short update"
    # TomTom shows up (as if installed): WowLink should use its arrow from now on
    lua.execute("""TomTom = { added = {}, removed = {},
      AddWaypoint = function(self, m, x, y, o) local u = { m, x, y, title = o.title, crazy = o.crazy, from = o.from }
        table.insert(self.added, u); return u end,
      RemoveWaypoint = function(self, u) table.insert(self.removed, u) end }""")
    g.SlashCmdList.WOWLINK("paste")
    win = g.WowLinkTextWindow
    win.edit.text = "this has no json"
    win.b2._scripts["OnClick"]()
    assert "Couldn't find the goal" in win.status.text
    reply = ("Great, here’s the plan:\n\n```json\n"
             '{"goal": {"title": "Redridge \u2014 hit 16", "summary": "Go.", "steps": ['
             '{"text": "Reach level 16", "check": {"level": 16}}, "Train at Stormwind", '
             '{"text": "Go there", "waypoint": {"map": 1433, "x": 0.3, "y": 0.45}}], '
             '"tips": ["Bring food"]}, "verdicts": {"4680": "Vendor: your new drop is better"}}\n```\nHave fun!')
    win.edit.text = reply
    win.b2._scripts["OnClick"]()
    wl = g.WowLink
    assert wl.goal.title == "Redridge - hit 16", wl.goal.title
    assert wl.goal.steps[2].text == "Train at Stormwind" and abs(wl.goal.steps[3].waypoint.x - 30) < 1e-9
    assert wl.goal.id == 2 and wl.current == 1
    lines.clear()
    g.TOOLTIP_FN(tt, lua.table(id=4680))
    assert lines and lines[0] == "Coach: Vendor: your new drop is better", lines
    lua.execute('WowLink_ItemsUpdated = { ["Testchar-Realm"] = os.time() + 100 }')  # wl.py verdicts written later
    lines.clear()
    g.TOOLTIP_FN(tt, lua.table(id=4680))
    assert lines == ["Coach: Vendor: weaker than your drops"], lines
    lua.execute('WowLink_ItemsUpdated = {}')
    g.STATE.level = 16
    g.FIRE("PLAYER_LEVEL_UP", 16)
    assert wl.char.goalState.done[1] and wl.current == 2
    tt_ = g.TomTom
    g.WAYPOINT = None
    wl.ToggleStep(wl, 2)  # current -> step 3, which has a waypoint
    assert len(tt_.added) == 1 and tt_.added[1].crazy and tt_.added[1]["from"] == "WowLink", "TomTom arrow set"
    assert abs(tt_.added[1][2] - 0.3) < 1e-9 and g.WAYPOINT is None, "TomTom used instead of the map pin"
    wl.ToggleStep(wl, 3)  # goal complete -> WowLink's waypoint removed
    assert len(tt_.removed) == 1 and lua.eval("rawequal")(tt_.removed[1], tt_.added[1]), "old TomTom waypoint removed"
    g.SlashCmdList.WOWLINK("tomtom")  # off -> map pin instead
    wl.ToggleStep(wl, 3)  # untick: step 3 current again
    assert len(tt_.added) == 1 and g.WAYPOINT and abs(g.WAYPOINT.position.x - 0.3) < 1e-9, "map pin when TomTom off"
    wl.ToggleStep(wl, 3)
    assert g.WAYPOINT is None, "our map pin cleared on completion"
    g.SlashCmdList.WOWLINK("tomtom")
    wl.ToggleStep(wl, 3)  # leave step 3 open (unticked by player) for the checks below
    # mailbox: read while open (headers + attachments), kept after it closes
    lua.execute("""
      GetInboxNumItems = function() return 2, 2 end
      GetInboxHeaderInfo = function(i)
        if i == 1 then return nil, nil, "Horde Auction House", "Auction expired: Chausses of Westfall", 0, 0, 29.4, true, false, false end
        return nil, nil, "Bob", "gold for you", 5000, 0, 3, false, false, false
      end
      GetInboxItemLink = function(i, j) if i == 1 and j == 1 then return "|cff1eff00|Hitem:6087::::::::14:::::|h[Chausses of Westfall]|h|r" end end
      GetInboxItem = function(i, j) return "Chausses of Westfall", 6087, 132592, 1, 2, true end
    """)
    assert g.WowLink.char.mail is None
    g.FIRE("MAIL_SHOW")
    g.FIRE("MAIL_CLOSED")
    mail = g.WowLink.char.mail
    assert mail and len(mail.letters) == 2 and mail.letters[1]["items"][1].id == 6087 and mail.letters[1]["items"][1].n == 1
    assert mail.letters[2].money == 5000 and mail.letters[2]["from"] == "Bob" and not mail.letters[2]["items"]
    lua.execute("GetInboxNumItems = function() return 0, 0 end")
    g.FIRE("MAIL_INBOX_UPDATE")  # closed: must not overwrite
    assert len(g.WowLink.char.mail.letters) == 2
    # vendors: stock, prices and location, account-wide, recorded while the merchant window is open
    lua.execute("""
      local realUnitName = UnitName
      UnitName = function(u) if u == "npc" then return "Gryan's Supplier" end return realUnitName(u) end
      GetMerchantNumItems = function() return 2 end
      GetMerchantItemInfo = function(i)
        if i == 1 then return "Chausses of Westfall", 1, 4936, 1, -1, true, true, false end
        return "Flask of Oil", 2, 120, 5, 3, true, false, false
      end
      GetMerchantItemLink = function(i) if i == 1 then return "|cff1eff00|Hitem:6087::::::::14:::::|h[Chausses of Westfall]|h|r" end end
    """)
    g.FIRE("MERCHANT_SHOW")
    g.FIRE("MERCHANT_CLOSED")
    lua.execute("GetMerchantNumItems = function() return 0 end")
    g.FIRE("MERCHANT_UPDATE")  # closed: must not overwrite
    # trainers: what they teach, cost, level and skill requirements
    lua.execute("""
      UnitName = function(u) if u == "npc" then return "Harruk" end return "Testchar" end
      GetNumTrainerServices = function() return 3 end
      GetTrainerServiceInfo = function(i)
        return ({ "Arms", "Overpower", "Cleave" })[i], ({ "", "Rank 2", "Rank 1" })[i], ({ "header", "available", "unavailable" })[i]
      end
      GetTrainerServiceCost = function(i) return ({ 0, 2000, 3600 })[i] end
      GetTrainerServiceLevelReq = function(i) return ({ 0, 28, 40 })[i] end
      GetTrainerServiceSkillReq = function() return nil end
    """)
    g.FIRE("TRAINER_SHOW")
    g.FIRE("TRAINER_CLOSED")
    tr = g.WowLinkDB.trainers["Harruk @ " + g.GetZoneText()]
    assert tr and len(tr.list) == 2 and tr.list[1].name == "Overpower" and tr.list[1].group == "Arms", tr
    assert tr.list[1].cost == 2000 and tr.list[2].state == "unavailable" and tr.list[2].level == 40
    # Forever's order: name, type, icon
    lua.execute('GetTrainerServiceInfo = function(i) return ({ "Arms", "Overpower", "Cleave" })[i], ({ "header", "available", "unavailable" })[i], 136246 end')
    g.FIRE("TRAINER_SHOW")
    tr = g.WowLinkDB.trainers["Harruk @ " + g.GetZoneText()]
    assert tr.list[1].state == "available" and tr.list[1].rank is None and tr.list[1].group == "Arms", "Forever argument order"
    lua.execute('GetTrainerServiceInfo = function(i) return ({ "Arms", "Overpower", "Cleave" })[i], ({ "", "Rank 2", "Rank 1" })[i], ({ "header", "available", "unavailable" })[i] end')
    g.FIRE("TRAINER_SHOW")
    g.FIRE("TRAINER_CLOSED")
    v = g.WowLinkDB.vendors["Gryan's Supplier @ " + g.GetZoneText()]
    assert v and v.map == 1436 and v.x == 56.1 and len(v["items"]) == 2, v
    assert v["items"][1].id == 6087 and v["items"][1].price == 4936 and v["items"][1].limited is None
    assert v["items"][2].stack == 5 and v["items"][2].limited == 3 and v["items"][2].unusable
    # a sync re-reads Auctionator for recorded vendor stock (a fresh scan reprices flips)
    v["items"][1].ah = 1
    lua.execute("""
      local byID = Auctionator.API.v1.GetAuctionPriceByItemID
      Auctionator.API.v1.GetAuctionPriceByItemID = function(c, id) if id == 6087 then return 15000 end return byID(c, id) end
      WowLink:Snapshot()
      Auctionator.API.v1.GetAuctionPriceByItemID = byID
    """)
    assert v["items"][1].ah == 15000 and g.WowLinkDB.prices[6087].p == 15000, "RefreshPrices on sync"
    # per-city AH books: what changes while an AH window is open is filed under that city
    lua.execute("""
      local byID, sub = Auctionator.API.v1.GetAuctionPriceByItemID, GetSubZoneText
      local now = 0
      Auctionator.API.v1.GetAuctionPriceByItemID = function(c, id) if id == 6087 and now > 0 then return now end return byID(c, id) end
      local npcFaction = "Horde"
      UnitExists = function(u) return u == "npc" or u == "player" end
      UnitFactionGroup = function(u) if u == "player" then return "Horde" end return npcFaction end
      FIRE("AUCTION_HOUSE_SHOW"); now = 15000; FIRE("COMMODITY_SEARCH_RESULTS_UPDATED", 2589); FIRE("AUCTION_HOUSE_CLOSED")
      -- a full scan files everything priced today, changed or not
      local zt = GetZoneText
      GetZoneText = function() return "Orgrimmar" end
      FIRE("AUCTION_HOUSE_SHOW"); FIRE("REPLICATE_ITEM_LIST_UPDATE"); FIRE("AUCTION_HOUSE_CLOSED")
      GetZoneText = zt
      -- a goblin auctioneer (no faction) somewhere off the known neutral towns
      npcFaction = nil
      GetSubZoneText = function() return "Goblin Market" end
      FIRE("AUCTION_HOUSE_SHOW"); now = 30000; FIRE("AUCTION_HOUSE_CLOSED")
      FIRE("AUCTION_HOUSE_CLOSED")  -- a second close is harmless
      GetSubZoneText, Auctionator.API.v1.GetAuctionPriceByItemID = sub, byID
      UnitExists, UnitFactionGroup = nil, nil
    """)
    zone = g.GetZoneText()
    ahp, ahc = g.WowLinkDB.ahPrices, g.WowLinkDB.ahCities
    assert ahp[zone][6087].p == 15000 and ahp["Goblin Market"][6087].p == 30000, "per-city AH books"
    lua.execute('Auctionator.API.v1.GetAuctionPriceByItemID_saved = Auctionator.API.v1.GetAuctionPriceByItemID; '
                'Auctionator.API.v1.GetAuctionPriceByItemID = function(c, id) if id == 6087 then return 30000 end end')
    assert lua.eval("(WowLink.AHPrice(nil, 6087))") == 15000, "faction AH price beats Auctionator's neutral one"
    lua.execute('Auctionator.API.v1.GetAuctionPriceByItemID = Auctionator.API.v1.GetAuctionPriceByItemID_saved')
    assert ahc["Goblin Market"].neutral and not ahc[zone].neutral, "goblin auctioneer = neutral AH"
    assert ahp[zone][2589].p == 35, "a searched item is filed even if its price didn't change"
    assert ahp["Orgrimmar"][2589].p == 35 and ahp["Orgrimmar"][6087] is None, "full scan files what was priced today"
    assert ahp["Goblin Market"][2589] is None, "unchanged prices aren't filed under the city"
    # gathering nodes: recorded when a Mining / Herb Gathering cast succeeds (modern and classic event args)
    lua.execute('C_Spell = { GetSpellName = function(id) return ({ [2575] = "Mining", [133] = "Fireball" })[id] end }')
    g.FIRE("UNIT_SPELLCAST_SENT", "player", "Iron Deposit", "guid-1", 2575)
    g.FIRE("UNIT_SPELLCAST_SUCCEEDED", "player", "guid-1", 2575)
    g.FIRE("UNIT_SPELLCAST_SENT", "player", "Iron Deposit", "guid-2", 2575)
    g.FIRE("UNIT_SPELLCAST_SUCCEEDED", "player", "guid-2", 2575)  # same spot: merges
    g.FIRE("UNIT_SPELLCAST_SENT", "player", "Bandit", "guid-3", 133)  # not gathering
    g.FIRE("UNIT_SPELLCAST_SUCCEEDED", "player", "guid-3", 133)
    g.FIRE("UNIT_SPELLCAST_SENT", "player", "Herb Gathering", "", "Peacebloom")  # classic args
    g.FIRE("UNIT_SPELLCAST_SUCCEEDED", "player", "Herb Gathering", "")
    nd = g.WowLinkDB.nodes
    iron = nd["1436:Iron Deposit"]
    assert iron and iron.kind == "mining" and len(iron.spots) == 1 and iron.spots[1].n == 2 and iron.spots[1].x == 56.1, iron
    assert nd["1436:Peacebloom"].kind == "herb" and "1436:Bandit" not in list(nd.keys())
    # known spots as map pins, through HereBeDragons when another addon provides it
    wlx = g.WowLink
    assert wlx.ShowNodes(wlx) is None, "no pin library: no pins, no error"
    lua.execute('''
      PINS = { world = {}, mini = {} }
      Minimap = CreateFrame("Frame")
      HBD_PINS_WORLDMAP_SHOW_PARENT = 1
      local lib = {
        RemoveAllWorldMapIcons = function() PINS.world = {} end,
        RemoveAllMinimapIcons = function() PINS.mini = {} end,
        AddWorldMapIconMap = function(_, ref, icon, map, x, y) table.insert(PINS.world, { icon = icon, map = map, x = x, y = y }) end,
        AddMinimapIconMap = function(_, ref, icon, map, x, y) table.insert(PINS.mini, { icon = icon, map = map, x = x, y = y }) end,
      }
      LibStub = setmetatable({}, { __call = function(_, name) return name == "HereBeDragons-Pins-2.0" and lib or nil end })
      WowLinkDB.nodes["1436:Gold Vein"] = { kind = "mining", node = "Gold Vein", map = 1436, spots = { { x = 56.4, y = 47.5, n = 1 }, { x = 20, y = 30, n = 5 } } }
    ''')
    assert wlx.ShowNodes(wlx) == 2 and len(g.PINS.world) == 2 and len(g.PINS.mini) == 2, "iron + gold at one spawn share a pin; herbs are off"
    shared = next(p for p in g.PINS.world.values() if abs(p.x - 0.561) < 1e-6)
    assert shared.map == 1436 and shared.icon.place.node == "Iron Deposit" and shared.icon.place.counts["Gold Vein"] == 1
    shared.icon._scripts.OnEnter(shared.icon)
    g.SlashCmdList.WOWLINK("nodes herbs")
    assert "Peacebloom" in [n for p in g.PINS.world.values() for n in p.icon.place.nodes.values()]
    g.SlashCmdList.WOWLINK("nodes")
    assert all(p.icon.place.kind == "herb" for p in g.PINS.world.values()), "mining off, herbs on"
    g.SlashCmdList.WOWLINK("nodes herbs"); g.SlashCmdList.WOWLINK("nodes")
    assert len(g.PINS.world) == 2
    lua.execute('WowLinkDB.nodes["1436:Gold Vein"] = nil; LibStub = nil')
    # zone connections: a walked crossing is recorded; a jump, a late sample and a flight are not; quest routing exits
    lua.execute("""
      ROUTE = { map = 1436, x = 0.0234, y = 0.4567 }
      T = 1000
      GetTime = function() return T end
      REAL_C_MAP = C_Map
      C_Map = setmetatable({
        GetWorldPosFromMapPos = false,
        GetBestMapForUnit = function() return ROUTE.map end,
        GetPlayerMapPosition = function() return { GetXY = function() return ROUTE.x, ROUTE.y end } end,
        GetMapInfo = function(id)
          if id == 1436 then return { name = "Westfall", parentMapID = 1415, mapType = 3 } end
          if id == 1433 then return { name = "Redridge Mountains", parentMapID = 1415, mapType = 3 } end
          if id == 9999 then return { name = "Jasperlode Mine", parentMapID = 1433, mapType = 5 } end
          return { name = "Eastern Kingdoms", mapType = 2 }
        end,
      }, { __index = REAL_C_MAP })
      C_QuestLog.GetNextWaypoint = function(id) if id == 65 then return 1436, 0.031, 0.502 end end
      C_QuestLog.GetNextWaypointText = function(id) return "Take the road to Redridge Mountains" end
      GetQuestUiMapID = function() return 1433 end
      WowLink.worldEnteredAt = nil
      WowLink:SamplePosition()
      T = 1002; ROUTE.map = 9999; ROUTE.x = 0.9781  -- a cave map inside Redridge: counts as Redridge
    """)
    g.FIRE("ZONE_CHANGED_NEW_AREA")
    lua.execute("""
      WowLink:SamplePosition()
      T = 1030; ROUTE.map = 1436                    -- 28 s later: no walk evidence
    """)
    g.FIRE("ZONE_CHANGED_NEW_AREA")
    lua.execute("""
      UnitOnTaxi = function() return true end
      WowLink:SamplePosition()
      T = 1031; ROUTE.map = 1433                    -- on a flight
    """)
    g.FIRE("ZONE_CHANGED_NEW_AREA")
    lua.execute("""
      UnitOnTaxi = nil
      T = 1100; ROUTE.map, ROUTE.x = 1433, 0.02; WowLink.lastPos = nil; WowLink:SamplePosition()
      T = 1102; ROUTE.map, ROUTE.x = 1436, 0.99; WowLink:SamplePosition()  -- the ticker sees it before the event
    """)
    g.FIRE("ZONE_CHANGED_NEW_AREA")
    lua.execute("""
      GetUnitSpeed = function() return 0 end                               -- carried across: a boat
      T = 1200; ROUTE.map, ROUTE.x = 1436, 0.50; WowLink.lastPos = nil; WowLink:SamplePosition()
      T = 1202; ROUTE.map, ROUTE.x = 1433, 0.50; WowLink:SamplePosition()
      GetUnitSpeed = nil
    """)
    st = g.WowLinkDB.routeStats
    assert st.walk == 2 and st.ride == 1 and st.gap == 1 and st.flight == 1, dict(st.items())
    back = g.WowLinkDB.crossings["1433>1436"]
    assert len(back.spots) == 1 and back.spots[1].n == 1 and not back.spots[1].ride, "ticker crossing counted once"
    boat = g.WowLinkDB.crossings["1436>1433"]
    assert len(boat.spots) == 2 and boat.spots[2].ride and not boat.spots[1].ride
    lua.execute('WowLinkDB.crossings["1433>1436"] = nil; table.remove(WowLinkDB.crossings["1436>1433"].spots)')
    # travel times: a flight (with a /reload in mid-air), a flight joined in mid-air, a boat with its wait
    lua.execute("""
      REAL_TIME = time
      time = function() return T end
      local function tick(n) for _ = 1, n do T = T + 2; WowLink:TrackTrip() end end
      TAXI = false
      UnitOnTaxi = function() return TAXI end
      TakeTaxiNode = function() end
      hooksecurefunc = function(name, fn) local o = _G[name]; _G[name] = function(...) o(...); fn(...) end end
      WowLink.taxiHooked = nil; WowLink:HookTaxi()
      WowLink.worldEnteredAt, WowLink.tripPos, WowLink.groundTicks = nil, nil, 0
      WowLink.taxiNodes = { { name = "Sentinel Hill, Westfall", slot = 1, current = true }, { name = "Lakeshire, Redridge", slot = 2 } }
      tick(5); TakeTaxiNode(2); TAXI = true; tick(60)
      WowLink.taxiPick, WowLink.groundTicks = nil, 0        -- /reload: only SavedVariables survive
      T = T + 20; tick(30); TAXI = false; tick(3)
      WowLink.groundTicks = 0; TAXI = true; tick(20); TAXI = false; tick(3)   -- no takeoff seen: not timed
      GetUnitSpeed = function() return SPEED end
      SPEED = 7; ROUTE.map, ROUTE.x = 1436, 0.10; tick(2)
      SPEED = 0; tick(1); ROUTE.x = 0.12; tick(29)          -- a minute on the dock, with a step between two samples
      for i = 1, 40 do ROUTE.x = 0.10 + i / 200; tick(1) end
      ROUTE.map = 1433
      for i = 1, 40 do ROUTE.x = 0.50 + i / 200; tick(1) end
      SPEED = 7; tick(35)
      GetUnitSpeed, UnitOnTaxi, TakeTaxiNode, hooksecurefunc = nil, nil, nil, nil
      time = REAL_TIME
    """)
    tr = g.WowLinkDB.trips
    assert sorted(tr.keys()) == ["fly:Sentinel Hill, Westfall>Lakeshire, Redridge", "ride:Westfall>Redridge Mountains"], list(tr.keys())
    fl, bo = tr["fly:Sentinel Hill, Westfall>Lakeshire, Redridge"], tr["ride:Westfall>Redridge Mountains"]
    assert fl.n == 1 and 198 <= fl.total <= 202, fl.total
    assert any("Flew: Sentinel Hill, Westfall to Lakeshire, Redridge in 3:2" in e.e for e in g.WowLink.char.journal.values())
    assert 158 <= bo.total <= 162 and 58 <= bo.wait <= 62, (bo.total, bo.wait)
    assert g.WowLinkDB.flying is None and g.WowLinkDB.riding is None
    lua.execute("C_Map = REAL_C_MAP; GetTime = nil; C_QuestLog.GetNextWaypoint = nil")
    cr = g.WowLinkDB.crossings
    assert list(cr.keys()) == ["1436>1433"], list(cr.keys())
    s = cr["1436>1433"].spots[1]
    assert cr["1436>1433"].fromZone == "Westfall" and cr["1436>1433"].toZone == "Redridge Mountains"
    assert s.fx == 2.3 and s.fy == 45.7 and s.tx == 97.8 and s.n == 1, (s.fx, s.fy, s.tx, s.n)
    exit_ = g.WowLinkDB.exits["1436:3:50"]
    assert exit_.text == "Take the road to Redridge Mountains" and exit_.toward["Redridge Mountains"] and exit_.x == 3.1, exit_
    # quest givers and turn-ins: the quest window's NPC, remembered for when the event fires after it closes
    lua.execute("""
      UnitName = function(u) if u == "npc" then return "Gryan Stoutmantle" end return "Testchar" end
      UnitGUID = function(u) if u == "npc" then return "Creature-0-4372-0-12-234-0000ABCDEF" end end
    """)
    g.FIRE("QUEST_DETAIL")
    lua.execute('UnitName = function(u) if u ~= "npc" then return "Testchar" end end; UnitGUID = function() end')
    g.FIRE("QUEST_ACCEPTED", 7, 65)  # classic args, window already closed
    g.FIRE("QUEST_ACCEPTED", 88)     # no NPC (an item or a shared quest)
    lua.execute("""
      UnitName = function(u) if u == "npc" then return "Gryan Stoutmantle" end return "Testchar" end
      UnitGUID = function(u) if u == "npc" then return "Creature-0-4372-0-12-234-0000ABCDEF" end end
    """)
    g.FIRE("QUEST_TURNED_IN", 12, 450, 0)
    qd = g.WowLinkDB.quests
    assert qd[65].giver.npc == "Gryan Stoutmantle" and qd[65].giver.npcId == 234 and qd[65].giver.x == 56.1, qd[65].giver
    assert qd[88].giver.noNpc and qd[88].giver.npc is None
    assert qd[12].ender.npc == "Gryan Stoutmantle" and qd[12].name == "Quest 12"
    lua.execute('UnitGUID = nil; UnitName = function(u) if u == "npc" then return "Harruk" end return "Testchar" end')
    # dungeon runs: entering, the group, boss kills and wipes, deaths; a corpse run continues the run
    lua.execute("""
      local realUnitName = UnitName
      IsInInstance = function() return true, "party" end
      GetInstanceInfo = function() return "The Deadmines", "party", 1, "Normal", 5, 0, false, 36 end
      GetNumGroupMembers = function() return 2 end
      UnitName = function(u) if u == "party1" then return "Sakkra" end return realUnitName(u) end
    """)
    g.FIRE("ZONE_CHANGED_NEW_AREA")
    g.FIRE("ENCOUNTER_END", 2741, "Rhahk'Zor", 1, 5, 1)
    g.FIRE("ENCOUNTER_END", 2746, "Captain Greenskin", 1, 5, 0)
    g.FIRE("PLAYER_DEAD")
    lua.execute("IsInInstance = function() return false end")
    g.FIRE("ZONE_CHANGED_NEW_AREA")  # released, running back
    c1 = g.WowLink.char
    assert c1.run and c1.run.left and not c1.runs, "left the instance: run held open for a corpse run"
    lua.execute('IsInInstance = function() return true, "party" end')
    g.FIRE("PLAYER_ENTERING_WORLD")
    g.FIRE("ENCOUNTER_END", 2746, "Captain Greenskin", 1, 5, 1)
    run = c1.run
    assert run.left is None and run.deaths == 1 and len(run.bosses) == 3 and run.bosses[3].kill, "back in: same run"
    assert run.group[1].name == "Sakkra" and run.group[1]["class"] == "PRIEST" and run.instance == 36
    lua.execute("IsInInstance = function() return false end")
    g.FIRE("ZONE_CHANGED_NEW_AREA")
    lua.execute("WowLink.char.run.left = time() - 4000")
    g.FIRE("ZONE_CHANGED_NEW_AREA")  # long gone: the run is filed
    assert c1.run is None and len(c1.runs) == 1 and c1.runs[1].name == "The Deadmines"
    lua.execute("IsInInstance = nil; GetInstanceInfo = nil; GetNumGroupMembers = nil")
    lua.execute('UnitName = function(u) if u == "npc" then return "Harruk" end return "Testchar" end')

    notes = g.WowLink.char.notes
    n0 = len(notes)
    g.RELOADED = False
    lua.execute("UnitOnTaxi = function() return true end")
    g.SlashCmdList.WOWLINK("sync")
    assert not g.RELOADED, "sync must not reload during a flight"
    g.SlashCmdList.WOWLINK("sync!")
    assert g.RELOADED, "sync! reloads during a flight"
    g.RELOADED = False
    g.SlashCmdList.WOWLINK("flightsync")
    g.SlashCmdList.WOWLINK("sync")
    assert g.RELOADED, "flightsync on: plain sync reloads during a flight"
    g.SlashCmdList.WOWLINK("flightsync")
    g.RELOADED = False
    lua.execute("UnitOnTaxi = nil")
    g.SlashCmdList.WOWLINK("sync off to Redridge")
    assert g.RELOADED and notes[len(notes)].text == "off to Redridge"
    g.FIRE("PLAYER_LOGOUT")

    (sv_dir / "WowLink.lua").write_text(g.SERIALIZE("WowLinkDB", g.WowLinkDB), encoding="utf-8")
    (tmp / "Logs" / "WoWChatLog.txt").write_text(
        "11/26 23:59:58.000  You receive loot: [Linen Cloth]x2.\n", encoding="utf-8")

    out = run_wl(["status"])
    assert "level 16" in out and "Redridge - hit 16" in out and "NEW" in out and "[>] current" in out
    assert "Weapon skills: Axes 74/80" in out, out
    assert "!! Goal may be stale (2 levels gained since it was written)" in out, out
    assert 'Cracked Leather Belt (#4680) is equipped, but the verdict says "Vendor:' in out, out
    out = run_wl(["loot"])
    assert "Chausses of Westfall" in out and "Agility 5" in out and "vs Legs" in out
    assert ("; 22 Block; Chance on hit: Wounds the target for 60 damage over 30 sec.; "
            "Use: Reduces your fall speed for 10 sec. (30 Min Cooldown)") in out, out
    assert "Sell Price" not in out and "74 Armor;" not in out, "only effect and block lines are kept"
    assert "Bind on Equip, tradeable, vendor 12s 34c, AH ~1g 50s 0c seen today" in out, out
    out = run_wl(["guild"])
    assert "# Pink Devilsaurs: 2 members, 1 online" in out, out
    assert "- Sakkra: 28 Paladin, Member, online in Tirisfal Glades  [BS/Mining]" in out, out
    assert "- Shot: 31 Rogue, Member, seen 2d ago" in out, out
    out = run_wl(["guild", "--online", "--levels", "25-30"])
    assert "Sakkra" in out and "Shot" not in out, out
    assert "Pink Devilsaurs" not in g.WowLinkTextWindow.edit.text, "roster stays out of the [copy] report"
    out = run_wl(["status", "--full"])
    assert "## Bank (1 kinds" in out
    assert "## Mailbox (2 letters" in out and "Chausses of Westfall x1 (#6087" in out and "money 50s" in out, out
    assert "Talents, Arms 3: Deep Wounds 3/3" in out and "Talents, Fury 0" in out, out[:1500]
    assert "## Flight paths on Eastern Kingdoms" in out and "Stonard, Swamp of Sorrows" in out
    assert "## Blacksmithing recipes (2 known, skill 157/225" in out, out[-800:]
    assert "- [yellow] Green Iron Helm, can make 1: 12x Iron Bar (17), 1x Citrine (1)" in out and "Gray (no skill-ups): 1" in out
    out = run_wl(["trainers", "harruk"])
    assert "Arms:" in out and "Overpower (Rank 2): available, 20s 0c, level 28" in out and "Cleave (Rank 1): unavailable" in out, out
    out = run_wl(["trainers", "cleave"])
    assert "Cleave (Rank 1): unavailable, 36s 0c, level 40  -- Harruk" in out, out
    out = run_wl(["vendors"])
    assert "Gryan's Supplier" in out and "2 items" in out and "@ 56.1, 47.2" in out, out
    out = run_wl(["nodes"])
    assert "Iron Deposit (mining): 1 spot(s), gathered 2x" in out and "56.1, 47.2" in out, out
    out = run_wl(["nodes", "--herb"])
    assert "Peacebloom" in out and "Iron Deposit" not in out, out
    out = run_wl(["routes"])
    assert "Westfall 2.3, 45.7 -> Redridge Mountains 97.8, 45.7" in out, out
    assert "Westfall 3.1, 50.2 [map 1436]: \"Take the road to Redridge Mountains\" toward Redridge Mountains" in out, out
    assert "Timed flights and boats" in out and "Sentinel Hill, Westfall -> Lakeshire, Redridge: 3:2" in out and "wait 1:0" in out, out
    out = run_wl(["routes", "westfall", "--to", "redridge"])
    assert "About " in out and " min" in out, out
    assert "1. Westfall -> Redridge Mountains: walked: Westfall 2.3, 45.7" in out, out
    run_wl(["routes", "link", "Redridge Mountains", "Durotar", "boat (test)"])
    run_wl(["routes", "node", "Red Dock", "Redridge Mountains", "1433", "20.5", "60"])
    run_wl(["routes", "node", "Pale Dock", "Tirisfal Glades", "1420", "60", "60", "test"])
    run_wl(["routes", "link", "Red Dock", "Pale Dock", "boat (dock)"])
    out = run_wl(["routes", "west", "--to", "tirisfal"])
    assert "-> Red Dock: Red Dock: Redridge Mountains 20.5, 60.0 [map 1433]" in out and "boat (dock)" in out, out
    assert "Pale Dock: Tirisfal Glades" in run_wl(["routes", "tirisfal"]), "a zone lists its places"
    assert "1 node(s) and 1 link(s)" in run_wl(["routes", "unnode", "Red Dock"])
    out = run_wl(["routes", "west", "--to", "durotar"])
    assert "2 leg(s)" in out and "2. Redridge Mountains -> Durotar: boat (test)" in out, out
    out = run_wl(["quests"])
    assert "from: Gryan Stoutmantle npc 234, " in out and "[map 1436] @ 56.1, 47.2" in out, out
    assert "(no NPC: an item, a shared quest or an area)" in out, out
    out = run_wl(["runs"])
    assert "1 run(s) in 1 instance(s): The Deadmines" in out, out
    assert "bosses killed: Rhahk'Zor, Captain Greenskin; wipes: Captain Greenskin; deaths 1" in out, out
    assert "group: Sakkra (16 Priest)" in out or "group: Sakkra (" in out, out
    out = run_wl(["runs", "testchar", "deadmines"])
    assert "The Deadmines" in out, out
    out = run_wl(["quests", "gryan"])
    assert "#65" in out and "#12" in out and "#88" not in out, out
    out = run_wl(["done", "65", "12"])
    assert "from: Gryan Stoutmantle" in out and "turn in: Gryan Stoutmantle" in out, out
    out = run_wl(["vendors", "--item", "oil"])
    assert "Flask of Oil: 1s 20c for 5, limited: 3 left, red (can't use/learn yet)" in out, out
    out = run_wl(["vendors", "gryan"])
    assert "Chausses of Westfall #6087: 49s 36c, AH ~1g 50s 0c seen today [" in out and "LEGS" in out, out
    out = run_wl(["flips"])
    assert "Chausses" not in out, "unlimited vendor stock is not a flip by default"
    out = run_wl(["flips", "--all"])
    assert "Chausses of Westfall #6087, buy 49s 36c, AH ~1g 50s 0c" in out and "+93s 14c each" in out, out
    out = run_wl(["flips", "--crafts"])
    assert "+4g 26s 0c: Green Iron Helm (Blacksmithing, yellow), sells ~5g 0c" in out, out
    assert "12x Iron Bar AH, 1x Citrine AH" in out and "Buy from a vendor" not in out, out
    assert "+9g 1s 0c: Copper Bracers x2" in out, "made count multiplies the sale"
    out = run_wl(["flips", "--all", "--min", "1g"])
    assert "Chausses" not in out, out
    out = run_wl(["ah"])
    assert "Goblin Market (neutral): 1 prices" in out and "Orgrimmar (Horde)" in out, out
    out = run_wl(["ah", "chausses"])
    assert "Goblin Market (neutral): 3g 0c" in out and "(faction): 1g 50s 0c" in out, out
    out = run_wl(["flips", "--arb"])
    assert "+97s 35c each: Chausses of Westfall #6087: buy " in out and "list in Goblin Market at 2g 91s 0c" in out, out
    assert "Buy from a vendor" not in out, out
    run_wl(["done", "12", "65", "999"])
    prompt = run_wl(["prompt"])
    assert prompt.strip() in (ROOT / "PROMPT.md").read_text(encoding="utf-8"), "PROMPT.md is out of date: python tools/wl.py prompt"
    out = run_wl(["brief"])
    assert "You are my World of Warcraft coach" in out and "Chausses of Westfall" in out
    run_wl(["chat", "5"])

    # `changes`: a second sync with more money and a new bag item, diffed against the first
    out = subprocess.run([sys.executable, str(proj / "tools" / "wl.py"), "changes"], capture_output=True,
                         text=True, encoding="utf-8", env=env)
    assert out.returncode != 0 and "only one snapshot" in out.stderr, out.stderr
    lua.execute("""
      local s = WowLinkDB.chars["Testchar-Realm"].snapshot
      s.t = s.t + 600; s.money = (s.money or 0) + 12345
      table.insert(s.bags, { id = 4306, name = "Silk Cloth", n = 7 })
    """)
    (sv_dir / "WowLink.lua").write_text(g.SERIALIZE("WowLinkDB", g.WowLinkDB), encoding="utf-8")
    out = run_wl(["changes"])
    assert "Money +1g 23s 45c" in out, out
    assert "Gained: Silk Cloth +7 (#4306)" in out, out
    out = run_wl(["changes"])
    assert "no new sync since you last asked" in out and "Silk Cloth +7" in out, out

    # --- session 2: reload picks the same goal up without resetting progress
    lua2 = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua2.execute(STUBS)
    lua2.execute((sv_dir / "WowLink.lua").read_text(encoding="utf-8"))
    for name in ("Inbox.lua", "Core.lua", "Tracker.lua", "Nodes.lua", "Chat.lua"):
        lua2.execute((proj / "WowLink" / name).read_text(encoding="utf-8"))
    g2 = lua2.globals()
    g2.STATE.level, g2.STATE["items"][2589], g2.STATE.completed[12] = 16, 10, True
    g2.FIRE("ADDON_LOADED", "WowLink")
    g2.FIRE("PLAYER_LOGIN")
    st2 = g2.WowLinkDB.chars["Testchar-Realm"].goalState
    assert g2.WowLink.goal.title == "Redridge - hit 16" and st2.done[1] and st2.done[2] and g2.WowLink.current == 3, "pasted goal and progress survive reload"
    lines2 = []
    g2.GameTooltip.AddLine = lambda self, t, *a: lines2.append(t)
    g2.TOOLTIP_FN(g2.GameTooltip, lua2.table(id=4680))
    assert lines2 == ["Coach: Vendor: your new drop is better"], lines2
    # WoW Forever: classic-looking talent window backed by the trait system
    lua2.execute("""
      GetNumTalentTabs, GetNumTalents, GetTalentInfo = nil, nil, nil
      local N = { [1] = { x = 100, y = 10, r = 3, m = 3, s = 12294 }, [2] = { x = 1500, y = 10, r = 0, m = 5, s = 1 },
                  [3] = { x = 2900, y = 20, r = 5, m = 5, s = 12298 } }
      C_ClassTalents = { GetActiveConfigID = function() return 7 end }
      C_Traits = {
        GetConfigInfo = function(c) return { treeIDs = { 70 } } end,
        GetTreeNodes = function(t) return { 1, 2, 3 } end,
        GetNodeInfo = function(c, id) local n = N[id]; return { ID = id, posX = n.x, posY = n.y, ranksPurchased = n.r,
          maxRanks = n.m, activeEntry = { entryID = id * 10 }, isVisible = true } end,
        GetEntryInfo = function(c, e) return { definitionID = e + 1 } end,
        GetDefinitionInfo = function(d) return { spellID = N[(d - 1) / 10].s } end }
      C_Spell = { GetSpellName = function(id) return ({ [12294] = "Mortal Strike", [12298] = "Shield Specialization" })[id] end }
      GetNumSpecializations = function() return 3 end
      C_SpecializationInfo = { GetSpecializationInfo = function(i) return 70 + i, ({ "Arms", "Fury", "Protection" })[i] end }
    """)
    g2.WowLink.Snapshot(g2.WowLink)
    tal = g2.WowLinkDB.chars["Testchar-Realm"].snapshot.talents
    assert tal and tal[1].name == "Arms" and tal[1].spent == 3 and tal[1].list[1].name == "Mortal Strike", "trait talents"
    assert tal[2].spent == 0 and tal[3].name == "Protection" and tal[3].list[1].name == "Shield Specialization" and tal[3].list[1].max == 5
    assert tal[2].open[1].max == 5 and tal[2].open[1].row == 1 and tal[3].list[1].row == 2, "untaken talents and rows"
    lua2.execute("C_Traits.GetTraitDescription = function(e, r) return '|cffffffffIncreases|r block\\nchance by 1%.' end")
    g2.WowLink.Snapshot(g2.WowLink)
    assert g2.WowLinkDB.chars["Testchar-Realm"].snapshot.talents[3].list[1].desc == "Increases block chance by 1%.", "talent tooltip text"
    bf = g2.WowLinkDB.chars["Testchar-Realm"].snapshot.bagFrames
    assert bf[1].name == "Backpack" and bf[1].slots == 2, "backpack recorded"
    assert bf[2].name == "Small Silk Pack" and bf[2].id == 4245 and bf[2].slots == 10 and bf[2].free == 10, "worn bag recorded"
    # a blank logout (no gear, 0 XP to level) must not replace a good snapshot
    good_t = g2.WowLinkDB.chars["Testchar-Realm"].snapshot.t
    lua2.execute("_xpmax, _invlink = UnitXPMax, GetInventoryItemLink; UnitXPMax = function() return 0 end; GetInventoryItemLink = function() return nil end; time = function() return 1999999999 end")
    g2.WowLink.Snapshot(g2.WowLink)
    assert g2.WowLinkDB.chars["Testchar-Realm"].snapshot.t == good_t, "blank logout kept the last good snapshot"
    assert g2.WowLinkDB.chars["Testchar-Realm"].snapshotSkipped == 1999999999, "the skipped save is noted"
    # an instant logout (inn) can blank the logout snapshot, so keep a recent one in memory:
    # straight away on a logout countdown or on starting to rest, else at most once a minute on data events
    lua2.execute("UnitXPMax, GetInventoryItemLink = _xpmax, _invlink; time = function() return 2000000000 end")
    g2.FIRE("PLAYER_CAMPING")
    assert g2.WowLinkDB.chars["Testchar-Realm"].snapshot.t == 2000000000, "logout countdown takes a snapshot"
    assert g2.WowLinkDB.chars["Testchar-Realm"].snapshotSkipped is None, "a good snapshot clears the skipped note"
    lua2.execute("time = function() return 2000000030 end")
    g2.WowLink.Refresh(g2.WowLink, True)
    assert g2.WowLinkDB.chars["Testchar-Realm"].snapshot.t == 2000000000, "data events snapshot at most once a minute"
    lua2.execute("time = function() return 2000000061 end")
    g2.WowLink.Refresh(g2.WowLink, True)
    assert g2.WowLinkDB.chars["Testchar-Realm"].snapshot.t == 2000000061, "a minute later, data events snapshot again"
    lua2.execute("time = function() return 1999999999 end")
    # goal slots: a craft goal beside the quest goal, each with its own progress; mode switch and auto mode
    wl2, c2 = g2.WowLink, g2.WowLinkDB.chars["Testchar-Realm"]
    ok, msg = wl2.ImportReply(wl2, json.dumps({"slot": "craft", "title": "Blacksmithing to 200", "steps": [
        {"text": "Smelt Steel"}, {"text": "Reach 200", "check": {"skill": "Blacksmithing", "rank": 200}}]}))
    assert ok and wl2.slot == "craft" and wl2.goal.title == "Blacksmithing to 200", msg
    assert c2.goalStates.quest.done[1] and not c2.goalState.done[1], "each slot keeps its own progress"
    assert wl2.watchingCombat and g2.EVENTS.PLAYER_REGEN_DISABLED, "combat watched while not in quest mode"
    g2.FIRE("PLAYER_REGEN_DISABLED")
    assert wl2.slot == "quest" and c2.goalState.done[1], "combat flips to the quest goal"
    assert not wl2.watchingCombat and not g2.EVENTS.PLAYER_REGEN_DISABLED, "no combat watch in quest mode"
    lua2.execute("IsResting = function() return true end")
    g2.FIRE("PLAYER_UPDATE_RESTING")
    assert wl2.slot == "craft", "resting flips to the craft goal"
    g2.SlashCmdList.WOWLINK("mode")
    assert wl2.slot == "quest"
    g2.SlashCmdList.WOWLINK("automode")
    g2.SlashCmdList.WOWLINK("mode craft")
    assert wl2.slot == "craft" and not wl2.watchingCombat, "auto mode off: no combat watch"
    g2.SlashCmdList.WOWLINK("automode")
    assert wl2.watchingCombat
    g2.SlashCmdList.WOWLINK("mode nope")
    assert wl2.slot == "craft"
    # opening a crafting profession shows the craft goal; First Aid and Cooking don't
    g2.SlashCmdList.WOWLINK("mode quest")
    lua2.execute('GetTradeSkillLine = function() return "First Aid", 223, 225 end')
    g2.FIRE("TRADE_SKILL_SHOW")
    assert wl2.slot == "quest", "First Aid window keeps the quest goal"
    # a goal in a slot not on show still ticks its auto steps
    lua2.execute('''local c = WowLinkDB.chars["Testchar-Realm"]
      c.pasted = c.pasted or {}
      c.pasted.travel = { id = 77, updated = 2100000000, title = "Flights", steps = {
        { text = "Easy", check = { level = 1 } }, { text = "Manual" } } }''')
    wl2.Evaluate(wl2)
    assert wl2.slot == "quest" and c2.goalStates.travel.done[1] and not c2.goalStates.travel.done[2], "hidden slot auto-ticks"
    lua2.execute('WowLinkDB.chars["Testchar-Realm"].pasted.travel = nil')
    lua2.execute('GetTradeSkillLine = function() return "Blacksmithing", 185, 225 end')
    g2.FIRE("TRADE_SKILL_SHOW")
    assert wl2.slot == "craft", "crafting window shows the craft goal"
    (sv_dir / "WowLink.lua").write_text(g2.SERIALIZE("WowLinkDB", g2.WowLinkDB), encoding="utf-8")
    out = run_wl(["status"])
    assert "## Current goal [craft] #" in out and "Blacksmithing to 200" in out, out
    assert "## Other goal [quest] #" in out and "Redridge - hit 16" in out, out
    r = subprocess.run([sys.executable, str(proj / "tools" / "wl.py"), "goal", "Testchar-Realm", "-", "--slot", "craft"],
                       input=json.dumps({"title": "Mithril to 225", "steps": [{"text": "Buy Mithril"}]}),
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "[craft]" in r.stdout, r.stdout + r.stderr
    assert (proj / "goals" / "Testchar-Realm.craft.json").exists() and (proj / "goals" / "Testchar-Realm.json").exists()
    inbox = (proj / "WowLink" / "Inbox.lua").read_text(encoding="utf-8")
    assert 'slots = {' in inbox and "Mithril to 225" in inbox, inbox[:600]
    out = run_wl(["show", "Testchar-Realm", "--slot", "craft"])
    assert "Mithril to 225" in out
    out = run_wl(["chars"])
    assert "[craft]" in out and "[quest]" in out, out
    run_wl(["verdict", "Testchar-Realm", "9999", "Sell: long gone"])
    out = run_wl(["verdict", "Testchar-Realm", "--prune"])
    assert "cleared #9999" in out and "1 verdict(s)" in out and "#4680" not in out and "#6087" not in out, out
    test_loaders()
    print("\nALL OK")


if __name__ == "__main__":
    main()
