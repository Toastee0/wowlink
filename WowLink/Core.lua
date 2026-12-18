-- WowLink core: snapshots your progress for your AI coach, reads the goal it wrote
-- (Inbox.lua), and tracks which steps are done. Display and record only.

local WL = {}
_G.WowLink = WL

local JOURNAL_MAX = 200
local NOTES_MAX = 50

local function Print(msg)
	DEFAULT_CHAT_FRAME:AddMessage("|cff4fc3f7WowLink|r: " .. tostring(msg))
end
WL.Print = Print

------------------------------------------------------------------------
-- API shims (Forever runs classic content on the modern client; keep both paths)
------------------------------------------------------------------------

local function QuestDone(id)
	if C_QuestLog and C_QuestLog.IsQuestFlaggedCompleted then
		return C_QuestLog.IsQuestFlaggedCompleted(id) and true or false
	elseif IsQuestFlaggedCompleted then
		return IsQuestFlaggedCompleted(id) and true or false
	end
	return false
end

local function ItemCount(id)
	if C_Item and C_Item.GetItemCount then return C_Item.GetItemCount(id) or 0 end
	if GetItemCount then return GetItemCount(id) or 0 end
	return 0
end

local function LinkName(link)
	return link and link:match("%[(.-)%]") or nil
end

local function ItemInfo(link)
	if C_Item and C_Item.GetItemInfo then return C_Item.GetItemInfo(link) end
	return GetItemInfo(link)
end

-- Green "Equip:", "Use:" and "Chance on hit:" tooltip lines (procs, bleeds, on-use effects),
-- which GetItemStats leaves out. Reads tooltip data only; never uses the item.
local EFFECT_PREFIXES
local scanTip
local function TooltipLines(link)
	if C_TooltipInfo and C_TooltipInfo.GetHyperlink then
		local ok, data = pcall(C_TooltipInfo.GetHyperlink, link)
		if ok and type(data) == "table" and type(data.lines) == "table" then
			local out = {}
			for _, l in ipairs(data.lines) do
				if type(l) == "table" and type(l.leftText) == "string" then out[#out + 1] = l.leftText end
			end
			return out
		end
	end
	if CreateFrame and WorldFrame then
		if scanTip == nil then
			local ok, tip = pcall(CreateFrame, "GameTooltip", "WowLinkScanTip", nil, "GameTooltipTemplate")
			scanTip = (ok and tip and tip.SetHyperlink and tip.NumLines) and tip or false
		end
		if not scanTip then return nil end
		local ok = pcall(function()
			scanTip:SetOwner(WorldFrame, "ANCHOR_NONE")
			scanTip:ClearLines()
			scanTip:SetHyperlink(link)
		end)
		if not ok then return nil end
		local out = {}
		for i = 1, scanTip:NumLines() or 0 do
			local fs = _G["WowLinkScanTipTextLeft" .. i]
			local t = fs and fs.GetText and fs:GetText()
			if type(t) == "string" then out[#out + 1] = t end
		end
		scanTip:Hide()
		return out
	end
	return nil
end

local function ItemEffects(link)
	if not EFFECT_PREFIXES then
		EFFECT_PREFIXES = {}
		for _, p in ipairs({ ITEM_SPELL_TRIGGER_ONEQUIP or "Equip:", ITEM_SPELL_TRIGGER_ONUSE or "Use:",
			ITEM_SPELL_TRIGGER_ONPROC or "Chance on hit:" }) do
			if type(p) == "string" and p ~= "" then EFFECT_PREFIXES[#EFFECT_PREFIXES + 1] = p end
		end
	end
	local lines = TooltipLines(link)
	if not lines then return nil end
	-- shield block value ("22 Block") is a white line that GetItemStats leaves out
	local blockPat = "^" .. (type(SHIELD_BLOCK_TEMPLATE) == "string" and SHIELD_BLOCK_TEMPLATE or "%d Block")
		:gsub("[%(%)%.%+%-%*%?%[%]%^%$]", "%%%0"):gsub("%%[ds]", "%%d+") .. "$"
	local fx = {}
	for _, raw in ipairs(lines) do
		local t = raw:gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""):gsub("|4[^:;]*:([^;]*);", "%1")
			:gsub("%s+", " "):gsub("^ ", ""):gsub(" $", "")
		if t:find(blockPat) or t:find("^%d+ Block$") then fx[#fx + 1] = t end
		for _, p in ipairs(EFFECT_PREFIXES) do
			if t:sub(1, #p) == p then
				fx[#fx + 1] = t:sub(1, 200)
				break
			end
		end
		if #fx >= 4 then break end
	end
	return #fx > 0 and fx or nil
end

-- Item level, slot, stats and effects, so your AI can judge upgrades.
local function ItemDetail(link)
	local name, _, quality, ilvl, reqLevel, itype, sub, _, equipLoc, _, sellPrice, _, _, bindType = ItemInfo(link)
	local d = { id = tonumber(link:match("item:(%d+)")), name = name or LinkName(link), q = quality,
		ilvl = ilvl, req = reqLevel, type = itype, sub = sub,
		vendor = (sellPrice and sellPrice > 0) and sellPrice or nil, -- copper, per item
		bind = ({ [1] = "BoP", [2] = "BoE", [3] = "BoU", [4] = "Quest" })[bindType or 0] }
	if equipLoc and equipLoc ~= "" and equipLoc ~= "INVTYPE_NON_EQUIP_IGNORE" then
		d.slot = equipLoc:gsub("^INVTYPE_", "")
		local getStats = (C_Item and C_Item.GetItemStats) or GetItemStats
		local ok, stats = pcall(getStats, link)
		if ok and type(stats) == "table" then
			d.stats = {}
			for k, v in pairs(stats) do
				if k == "RESISTANCE0_NAME" then k = "ARMOR" end
				-- RESISTANCE1-6_NAME duplicate the named resistance stats; skip them
				if not k:find("^RESISTANCE%d_NAME$") then
					d.stats[(k:gsub("^ITEM_MOD_", ""):gsub("_SHORT$", ""))] = v
				end
			end
		end
		d.fx = ItemEffects(link)
	end
	return d
end
WL.ItemDetail = ItemDetail

local function MapInfo(mapID)
	if mapID and C_Map and C_Map.GetMapInfo then return C_Map.GetMapInfo(mapID) end
end

local function QuestTitle(id)
	if C_QuestLog and C_QuestLog.GetTitleForQuestID then
		local t = C_QuestLog.GetTitleForQuestID(id)
		if t then return t end
	end
	return WL.titles and WL.titles[id] or ("quest " .. tostring(id))
end

local function ReadQuestLog()
	local out = {}
	WL.titles = WL.titles or {}
	if C_QuestLog and C_QuestLog.GetInfo and C_QuestLog.GetNumQuestLogEntries then
		for i = 1, C_QuestLog.GetNumQuestLogEntries() do
			local info = C_QuestLog.GetInfo(i)
			if info and not info.isHeader and not info.isHidden and info.questID then
				local q = { id = info.questID, title = info.title, level = info.level,
					complete = (C_QuestLog.IsComplete and C_QuestLog.IsComplete(info.questID)) and true or false, obj = {} }
				local objs = C_QuestLog.GetQuestObjectives and C_QuestLog.GetQuestObjectives(info.questID)
				for _, o in ipairs(objs or {}) do
					q.obj[#q.obj + 1] = (o.finished and "[x] " or "[ ] ") .. (o.text or "")
				end
				WL.titles[q.id] = q.title
				out[#out + 1] = q
			end
		end
	elseif GetNumQuestLogEntries and GetQuestLogTitle then
		for i = 1, (GetNumQuestLogEntries()) do
			local title, level, _, isHeader, _, isComplete, _, questID = GetQuestLogTitle(i)
			if title and not isHeader then
				local q = { id = questID, title = title, level = level,
					complete = (isComplete == 1 or isComplete == true), failed = (isComplete == -1), obj = {} }
				for j = 1, (GetNumQuestLeaderBoards and GetNumQuestLeaderBoards(i) or 0) do
					local text, _, finished = GetQuestLogLeaderBoard(j, i)
					q.obj[#q.obj + 1] = (finished and "[x] " or "[ ] ") .. (text or "")
				end
				if questID then WL.titles[questID] = title end
				out[#out + 1] = q
			end
		end
	end
	return out
end

local function ReadSkills()
	local out = {}
	local SI = C_SkillInfo
	if SI and SI.GetNumSkillLines and SI.GetSkillLineInfo then
		-- Forever: a namespaced copy of the classic skill list (weapon skills, Defense, professions)
		local header
		local n = SI.GetNumSkillLines()
		-- what this client returns, until the shape is known (shown by wl.py status --full)
		local raw = { "n=" .. tostring(n) }
		for i = 1, math.min(tonumber(n) or 0, 3) do
			local r = { pcall(SI.GetSkillLineInfo, i) }
			local parts = {}
			for j = 1, math.min(#r, 12) do
				local v = r[j]
				if type(v) == "table" then
					local kv = {}
					for k, x in pairs(v) do kv[#kv + 1] = tostring(k) .. "=" .. tostring(x) end
					table.sort(kv)
					v = "{" .. table.concat(kv, ";") .. "}"
				end
				parts[#parts + 1] = tostring(v)
			end
			raw[#raw + 1] = i .. ":" .. table.concat(parts, ",")
		end
		WL.skillInfoRaw = table.concat(raw, " | "):sub(1, 1500)
		for i = 1, tonumber(n) or 0 do
			local r = { SI.GetSkillLineInfo(i) }
			local name, isHeader, rank, maxRank
			if type(r[1]) == "table" then
				local t = r[1]
				name = t.skillName or t.name
				isHeader = t.isHeader or t.header
				rank = t.skillRank or t.rank or t.currentRank
				maxRank = t.skillMaxRank or t.maxRank or t.max
				if i == 1 then
					local keys = {}
					for k in pairs(t) do keys[#keys + 1] = tostring(k) end
					table.sort(keys)
					WL.skillInfoKeys = table.concat(keys, ",")
				end
			else
				name, isHeader, rank, maxRank = r[1], r[2], r[4], r[7]
			end
			if isHeader then
				header = name
			elseif name then
				out[#out + 1] = { name = name, rank = rank, max = maxRank, cat = header }
			end
		end
		if #out > 0 then return out end
	end
	if GetNumSkillLines and GetSkillLineInfo then
		local header
		for i = 1, GetNumSkillLines() do
			local name, isHeader, _, rank, _, _, maxRank = GetSkillLineInfo(i)
			if isHeader then
				header = name
			elseif name then
				out[#out + 1] = { name = name, rank = rank, max = maxRank, cat = header }
			end
		end
	elseif GetProfessions and GetProfessionInfo then
		local p = { GetProfessions() }
		for k = 1, 6 do
			if p[k] then
				local name, _, rank, maxRank = GetProfessionInfo(p[k])
				if name then out[#out + 1] = { name = name, rank = rank, max = maxRank, cat = "Professions" } end
			end
		end
	end
	return out
end

local function SkillRank(name)
	name = name:lower()
	for _, s in ipairs(ReadSkills()) do
		if s.name and s.name:lower() == name then return s.rank or 0 end
	end
	return 0
end

-- Container IDs differ by client: classic bank = -1 plus bags 5-11; modern clients name them
-- in Enum.BagIndex (bank tabs, reagent bag). Collect whatever this client defines.
local function BagIDs(which)
	local ids, seen = {}, {}
	local function add(id) if id and not seen[id] then seen[id] = true; ids[#ids + 1] = id end end
	local E = Enum and Enum.BagIndex
	if which == "bags" then
		for b = 0, 4 do add(b) end
		if E then add(E.ReagentBag) end
	else
		add(E and E.Bank or -1)
		local tabs = false
		if E then
			for k = 1, 8 do
				if E["CharacterBankTab_" .. k] then add(E["CharacterBankTab_" .. k]); tabs = true end
				if E["BankBag_" .. k] then add(E["BankBag_" .. k]); tabs = true end
			end
		end
		if not tabs then
			local first = (NUM_BAG_SLOTS or 4) + 1
			for b = first, first + (NUM_BANKBAGSLOTS or 7) - 1 do add(b) end
		end
	end
	return ids
end

-- Auction House prices from Auctionator (optional addon), via its public API.
-- Returns copper and the age of that price in days, or nil. Raw: whatever AH was scanned last.
local function RawAHPrice(link, id)
	local api = Auctionator and Auctionator.API and Auctionator.API.v1
	if not api then return nil end
	local price
	if link and api.GetAuctionPriceByItemLink then
		local ok, v = pcall(api.GetAuctionPriceByItemLink, "WowLink", link)
		if ok then price = v end
	end
	if not price and id and api.GetAuctionPriceByItemID then
		local ok, v = pcall(api.GetAuctionPriceByItemID, "WowLink", id)
		if ok then price = v end
	end
	if type(price) ~= "number" or price <= 0 then return nil end
	local age
	if link and api.GetAuctionAgeByItemLink then
		local ok, v = pcall(api.GetAuctionAgeByItemLink, "WowLink", link)
		if ok and type(v) == "number" then age = v end
	end
	if age == nil and id and api.GetAuctionAgeByItemID then
		local ok, v = pcall(api.GetAuctionAgeByItemID, "WowLink", id)
		if ok and type(v) == "number" then age = v end
	end
	-- Account-wide price book, for crafting and flip margins on items no character holds.
	id = id or (link and tonumber(link:match("item:(%d+)")))
	if id and WowLinkDB then
		WowLinkDB.prices = WowLinkDB.prices or {}
		WowLinkDB.prices[id] = { p = price, a = age, t = time() }
	end
	return price, age
end

-- The player's own faction AH where one has been seen (per-city books, see WL:AHClosed),
-- else Auctionator's last price, which a neutral AH visit may have set.
local function FactionAHPrice(id)
	local best, bt
	for city, book in pairs(WowLinkDB and WowLinkDB.ahPrices or {}) do
		local info = WowLinkDB.ahCities and WowLinkDB.ahCities[city]
		local e = book[id]
		if e and e.p and not (info and info.neutral) and (not bt or (e.t or 0) > bt) then best, bt = e.p, e.t or 0 end
	end
	if best then return best, math.floor((time() - bt) / 86400) end
end

local function AHPrice(link, id)
	local price, age = RawAHPrice(link, id)
	id = id or (link and tonumber(link:match("item:(%d+)")))
	if id then
		local fp, fa = FactionAHPrice(id)
		if fp then return fp, fa end
	end
	return price, age
end
WL.AHPrice = AHPrice

local function ReadContainers(bagIDs)
	local counts, names, order, bound = {}, {}, {}, {}
	local numSlots = (C_Container and C_Container.GetContainerNumSlots) or GetContainerNumSlots
	if not numSlots then return {} end
	for _, bag in ipairs(bagIDs) do
		local okN, n = pcall(numSlots, bag)
		for slot = 1, (okN and n or 0) do
			local id, count, link
			if C_Container and C_Container.GetContainerItemInfo then
				local info = C_Container.GetContainerItemInfo(bag, slot)
				if info then id, count, link = info.itemID, info.stackCount, info.hyperlink end
			elseif GetContainerItemInfo then
				local _, c, _, _, _, _, l, _, _, iid = GetContainerItemInfo(bag, slot)
				id, count, link = iid, c, l
			end
			if id then
				if not counts[id] then order[#order + 1] = id end
				-- soulbound or still tradeable? (decides Auction House vs. vendor)
				if C_Item and C_Item.IsBound and ItemLocation and ItemLocation.CreateFromBagAndSlot then
					local okB, b = pcall(C_Item.IsBound, ItemLocation:CreateFromBagAndSlot(bag, slot))
					if okB and b ~= nil then
						bound[id] = bound[id] or {}
						bound[id][b and "yes" or "no"] = true
					end
				end
				counts[id] = (counts[id] or 0) + (count or 1)
				names[id] = names[id] or link
			end
		end
	end
	local out = {}
	for _, id in ipairs(order) do
		local d = names[id] and ItemDetail(names[id]) or { id = id }
		d.n = counts[id]
		if bound[id] then d.bound = bound[id].yes and (bound[id].no and "some" or true) or false end
		if d.bound ~= true then d.ah, d.ahAge = AHPrice(names[id], id) end -- only matters if it can be sold
		if not d.slot then d.stats, d.req, d.sub = nil, nil, nil end -- keep non-gear entries small
		out[#out + 1] = d
	end
	return out
end

local function ReadBags() return ReadContainers(BagIDs("bags")) end

-- The bags themselves (not what's in them): which bag sits in each slot, its size and free space,
-- so the AI can tell who needs bigger bags. Read only.
local function ReadContainerFrames(bagIDs)
	local numSlots = (C_Container and C_Container.GetContainerNumSlots) or GetContainerNumSlots
	local numFree = (C_Container and C_Container.GetContainerNumFreeSlots) or GetContainerNumFreeSlots
	local toInv = (C_Container and C_Container.ContainerIDToInventoryID) or ContainerIDToInventoryID
	if not numSlots then return nil end
	local out = {}
	-- Clients with bank tabs still answer for the old bank container (-1) with a size, though the
	-- items live in the tabs; leave it out there so the slot totals stay true.
	local E = Enum and Enum.BagIndex
	local tabs = E and E.CharacterBankTab_1 ~= nil
	for _, bag in ipairs(bagIDs) do
		local okN, n = pcall(numSlots, bag)
		if tabs and (bag == -1 or bag == E.Bank) then okN = false end
		if okN and n and n > 0 then
			local e = { bag = bag, slots = n }
			if numFree then
				local okF, free, family = pcall(numFree, bag)
				if okF then e.free = free; if family and family ~= 0 then e.family = family end end
			end
			if bag == 0 then
				e.name = "Backpack"
			elseif bag == -1 or (Enum and Enum.BagIndex and bag == Enum.BagIndex.Bank) then
				e.name = "Bank"
			elseif toInv and GetInventoryItemLink then
				local okI, inv = pcall(toInv, bag)
				local link = okI and inv and GetInventoryItemLink("player", inv)
				if link then
					e.id = tonumber(link:match("item:(%d+)"))
					e.name = link:match("%[(.-)%]")
					if e.name and e.name:find("(DNT)", 1, true) then e.name, e.id = "Bank tab", nil end
				end
			end
			out[#out + 1] = e
		end
	end
	return out
end
WL.ReadContainerFrames = ReadContainerFrames

-- The bank can only be read while it's open, so keep the last copy we saw.
-- Flight paths: like the bank, the game only shows them while a flight master's map is open.
local function ContinentName()
	local CONT = (Enum and Enum.UIMapType and Enum.UIMapType.Continent) or 2
	local id = C_Map and C_Map.GetBestMapForUnit and C_Map.GetBestMapForUnit("player")
	local last
	for _ = 1, 8 do
		local mi = id and MapInfo(id)
		if not mi then break end
		last = mi.name
		if mi.mapType == CONT then return mi.name end
		id = mi.parentMapID
	end
	return last or GetZoneText() or "?"
end

local function ReadTaxi()
	local nodes = {}
	if C_TaxiMap and C_TaxiMap.GetAllTaxiNodes and GetTaxiMapID then
		local ok, list = pcall(C_TaxiMap.GetAllTaxiNodes, GetTaxiMapID())
		if ok and type(list) == "table" then
			local S = Enum and Enum.FlightPathState
			for _, n in ipairs(list) do
				if n.name then
					local pos = n.position
					nodes[#nodes + 1] = { name = n.name, known = not (S and n.state == S.Unreachable),
						x = pos and pos.x, y = pos and pos.y }
				end
			end
		end
	end
	if #nodes == 0 and NumTaxiNodes and TaxiNodeName then
		for i = 1, NumTaxiNodes() do
			local t = TaxiNodeGetType and TaxiNodeGetType(i)
			local x, y
			if TaxiNodePosition then x, y = TaxiNodePosition(i) end
			nodes[#nodes + 1] = { name = TaxiNodeName(i), known = (t == "CURRENT" or t == "REACHABLE" or t == nil), x = x, y = y }
		end
	end
	return nodes
end

function WL:SaveFlightPaths()
	if not self.char then return end
	local ok, nodes = pcall(ReadTaxi)
	if not ok or #nodes == 0 then return end
	local cont = ContinentName()
	self.char.flight = self.char.flight or {}
	local old = self.char.flight[cont]
	local had = {}
	for _, n in ipairs(old and old.known or {}) do had[n] = true end
	local known, unknown = {}, {}
	for _, n in ipairs(nodes) do
		if n.known then
			known[#known + 1] = n.name
			if old and not had[n.name] then self:Log("Learned flight path: " .. n.name) end
		else
			unknown[#unknown + 1] = n.name
		end
	end
	table.sort(known); table.sort(unknown)
	-- where each flight master is (on the flight map's own map), for automatic waypoints
	local mapID = GetTaxiMapID and GetTaxiMapID()
	local pos = {}
	if mapID then
		for _, n in ipairs(nodes) do
			if n.x and n.y and n.x > 0 and n.y > 0 then
				pos[n.name] = { map = mapID, x = math.floor(n.x * 1000 + 0.5) / 10, y = math.floor(n.y * 1000 + 0.5) / 10 }
			end
		end
	end
	self.char.flight[cont] = { t = time(), known = known, unknown = unknown, pos = pos }
	-- new positions may give the current step a waypoint it didn't have
	if not (self.ttUID or self.mapPin) then self.lastWaypoint = nil end
	self:Refresh(true)
end

-- Flight maps can use their own map ID (Forever's Eastern Kingdoms flight map is 1463), which the
-- world map never shows. Convert through world coordinates to the zone map (or at least the
-- continent) so pins appear on the world map. x, y are 0-1; returns map, x, y (0-1) or nil.
local function ToZoneMap(map, x, y)
	if not (C_Map and C_Map.GetWorldPosFromMapPos and C_Map.GetMapPosFromWorldPos and CreateVector2D) then return nil end
	local ok, inst, world = pcall(C_Map.GetWorldPosFromMapPos, map, CreateVector2D(x, y))
	if not (ok and inst and world) then return nil end
	local ok2, cmap, cpos = pcall(C_Map.GetMapPosFromWorldPos, inst, world)
	if not (ok2 and cmap and cpos) then return nil end
	if C_Map.GetMapInfoAtPosition then
		local ok3, zi = pcall(C_Map.GetMapInfoAtPosition, cmap, cpos.x, cpos.y)
		if ok3 and zi and zi.mapID and zi.mapID ~= cmap then
			local ok4, _, zpos = pcall(C_Map.GetMapPosFromWorldPos, inst, world, zi.mapID)
			if ok4 and zpos and zpos.x >= 0 and zpos.x <= 1 and zpos.y >= 0 and zpos.y <= 1 then
				return zi.mapID, zpos.x, zpos.y
			end
		end
	end
	return cmap, cpos.x, cpos.y
end
WL.ToZoneMap = ToZoneMap

-- A step's waypoint: its own, or for "learn the X flight path" steps, that flight master's
-- position as last seen on a flight map (converted to its zone map).
function WL:StepWaypoint(step)
	if not step then return nil end
	if step.waypoint then return step.waypoint end
	local want = step.check and step.check.flight
	if not want then return nil end
	want = want:lower()
	for _, cont in pairs(self.char and self.char.flight or {}) do
		for name, p in pairs(cont.pos or {}) do
			if name:lower():find(want, 1, true) then
				local m, x, y = ToZoneMap(p.map, p.x / 100, p.y / 100)
				if m then
					return { map = m, x = math.floor(x * 1000 + 0.5) / 10, y = math.floor(y * 1000 + 0.5) / 10,
						label = name .. " (flight master)" }
				end
				return { map = p.map, x = p.x, y = p.y, label = name .. " (flight master)" }
			end
		end
	end
end

function WL:KnowsFlight(name)
	name = name:lower()
	for _, cont in pairs(self.char and self.char.flight or {}) do
		for _, n in ipairs(cont.known or {}) do
			if n:lower():find(name, 1, true) then return true end
		end
	end
	return false
end

function WL:SaveBank()
	if not (self.char and self.bankOpen) then return end
	local ok, items = pcall(ReadContainers, BagIDs("bank"))
	if ok and items then
		local okF, frames = pcall(ReadContainerFrames, BagIDs("bank"))
		self.char.bank = { t = time(), items = items, bagFrames = okF and frames or nil }
	end
end

-- Mailbox: like the bank, only readable while it's open; keep the last copy we saw.
-- Read only (headers and attachments); nothing is taken or sent.
function WL:SaveMail()
	if not (self.char and GetInboxNumItems and GetInboxHeaderInfo) then return end
	local okN, num = pcall(GetInboxNumItems)
	if not okN or not num then return end
	local letters = {}
	local maxAtt = ATTACHMENTS_MAX_RECEIVE or 16
	for i = 1, num do
		local _, _, sender, subject, money, cod, daysLeft, hasItem, _, wasReturned = GetInboxHeaderInfo(i)
		local m = { from = sender, subject = subject, days = daysLeft and math.floor(daysLeft * 10 + 0.5) / 10 }
		if money and money > 0 then m.money = money end
		if cod and cod > 0 then m.cod = cod end
		if wasReturned then m.returned = true end
		if hasItem and GetInboxItemLink then
			m.items = {}
			for j = 1, maxAtt do
				local link = GetInboxItemLink(i, j)
				if link then
					local d = ItemDetail(link) or { id = tonumber(link:match("item:(%d+)")) }
					local count = GetInboxItem and select(4, GetInboxItem(i, j)) -- name, itemID, texture, count
					d.n = tonumber(count) or 1
					if d.bound ~= true then d.ah, d.ahAge = AHPrice(link, d.id) end
					if not d.slot then d.stats, d.req, d.sub = nil, nil, nil end
					m.items[#m.items + 1] = d
				end
			end
		end
		letters[#letters + 1] = m
	end
	self.char.mail = { t = time(), letters = letters }
end

-- Recipes in the open profession window, with reagents, so the AI can plan skill-ups.
-- Classic clients use the GetTradeSkill* API; modern clients use C_TradeSkillUI.
local DIFF = { optimal = "orange", medium = "yellow", easy = "green", trivial = "gray" }
local DIFF_ENUM = { [0] = "orange", [1] = "yellow", [2] = "green", [3] = "gray" }

local function ItemIDFromLink(link)
	return link and tonumber(link:match("item:(%d+)")) or nil
end

local function ReadRecipesClassic()
	if not (GetNumTradeSkills and GetTradeSkillInfo and GetTradeSkillLine) then return nil end
	local prof, rank, max = GetTradeSkillLine()
	if not prof or prof == "" or prof == "UNKNOWN" then return nil end
	local list = {}
	for i = 1, GetNumTradeSkills() or 0 do
		local name, kind, avail = GetTradeSkillInfo(i)
		if name and kind ~= "header" and kind ~= "subheader" then
			local r = { name = name, diff = DIFF[kind] or kind, n = avail or 0, reagents = {} }
			if GetTradeSkillItemLink then r.id = ItemIDFromLink(GetTradeSkillItemLink(i)) end
			if GetTradeSkillNumMade then
				local okM, made = pcall(GetTradeSkillNumMade, i)
				if okM and type(made) == "number" and made > 1 then r.made = made end
			end
			for j = 1, (GetTradeSkillNumReagents and GetTradeSkillNumReagents(i)) or 0 do
				local rn, _, count, have = GetTradeSkillReagentInfo(i, j)
				local rid = GetTradeSkillReagentItemLink and ItemIDFromLink(GetTradeSkillReagentItemLink(i, j))
				r.reagents[#r.reagents + 1] = { name = rn, id = rid, count = count, have = have }
			end
			list[#list + 1] = r
		end
	end
	return prof, rank, max, list
end

local function ReadRecipesModern()
	local T = C_TradeSkillUI
	if not (T and T.GetAllRecipeIDs and T.GetRecipeInfo) then return nil end
	local prof, rank, max
	if T.GetBaseProfessionInfo then
		local p = T.GetBaseProfessionInfo()
		if p then prof, rank, max = p.professionName, p.skillLevel, p.maxSkillLevel end
	end
	if not prof or prof == "" then return nil end
	local list = {}
	for _, rid in ipairs(T.GetAllRecipeIDs() or {}) do
		local info = T.GetRecipeInfo(rid)
		if info and info.learned then
			local r = { name = info.name, diff = DIFF_ENUM[info.relativeDifficulty] or info.relativeDifficulty,
				n = info.numAvailable or 0, reagents = {} }
			local sch = T.GetRecipeSchematic and T.GetRecipeSchematic(rid, false)
			if sch then
				r.id = sch.outputItemID
				if type(sch.quantityMin) == "number" and sch.quantityMin > 1 then r.made = sch.quantityMin end
				for _, slot in ipairs(sch.reagentSlotSchematics or {}) do
					local rg = slot.reagents and slot.reagents[1]
					if rg and rg.itemID then
						local nm = (C_Item and C_Item.GetItemNameByID and C_Item.GetItemNameByID(rg.itemID))
							or (GetItemInfo and GetItemInfo(rg.itemID))
						r.reagents[#r.reagents + 1] = { name = nm, id = rg.itemID, count = slot.quantityRequired,
							have = ItemCount(rg.itemID) }
					end
				end
			end
			list[#list + 1] = r
		end
	end
	return prof, rank, max, list
end

function WL:SaveRecipes()
	if not self.char then return end
	local ok, prof, rank, max, list = pcall(ReadRecipesClassic)
	if not (ok and prof) then ok, prof, rank, max, list = pcall(ReadRecipesModern) end
	if not (ok and prof and list and #list > 0) then return end
	-- Look up AH prices for products and reagents (fills WowLinkDB.prices) for craft margins.
	local seen = {}
	for _, r in ipairs(list) do
		if r.id and not seen[r.id] then seen[r.id] = true; pcall(AHPrice, nil, r.id) end
		for _, rg in ipairs(r.reagents or {}) do
			if rg.id and not seen[rg.id] then seen[rg.id] = true; pcall(AHPrice, nil, rg.id) end
		end
	end
	self.char.recipes = self.char.recipes or {}
	local old = self.char.recipes[prof]
	self.char.recipes[prof] = { t = time(), rank = rank, max = max, list = list }
	if not old then Print("Recorded " .. #list .. " " .. prof .. " recipes for your AI.") end
end

-- Talents (classic-style trees): tab name, points spent, and every talent with a point in it.
local function ReadTalents()
	if not (GetNumTalentTabs and GetNumTalents and GetTalentInfo) then return nil end
	local out = {}
	for tab = 1, GetNumTalentTabs() or 0 do
		local tname
		if GetTalentTabInfo then
			for _, v in ipairs({ GetTalentTabInfo(tab) }) do
				if type(v) == "string" and not v:find("[/\]") then tname = v; break end -- skip ids and icon paths
			end
		end
		local t = { name = tname or ("Tree " .. tab), spent = 0, list = {} }
		for i = 1, GetNumTalents(tab) or 0 do
			local name, _, tier, col, rank, max = GetTalentInfo(tab, i)
			if name and (rank or 0) > 0 then
				t.spent = t.spent + rank
				t.list[#t.list + 1] = { name = name, rank = rank, max = max, tier = tier, col = col }
			end
		end
		out[#out + 1] = t
	end
	return #out > 0 and out or nil
end

-- Modern clients (and WoW Forever) keep talents in the trait system, even when the window looks classic.
-- Nodes are split into the class's specialization trees by horizontal position (trees sit side by side).
local function SpellName(id)
	if not id then return nil end
	if C_Spell and C_Spell.GetSpellName then return C_Spell.GetSpellName(id) end
	if GetSpellInfo then return (GetSpellInfo(id)) end
end

local function ReadTalentsTraits()
	local CT, T = C_ClassTalents, C_Traits
	if not (CT and CT.GetActiveConfigID and T and T.GetConfigInfo and T.GetTreeNodes and T.GetNodeInfo) then return nil end
	local config = CT.GetActiveConfigID()
	local ci = config and T.GetConfigInfo(config)
	if not (ci and ci.treeIDs and ci.treeIDs[1]) then return nil end
	local nodes, minX, maxX = {}, math.huge, -math.huge
	for _, tree in ipairs(ci.treeIDs) do
		for _, nodeID in ipairs(T.GetTreeNodes(tree) or {}) do
			local n = T.GetNodeInfo(config, nodeID)
			if n and n.ID and n.ID ~= 0 and (n.isVisible ~= false) then
				local x = n.posX or 0
				if x < minX then minX = x end
				if x > maxX then maxX = x end
				local rank = n.ranksPurchased or n.currentRank or 0
				do
					local entry = (n.activeEntry and n.activeEntry.entryID) or (n.entryIDs and n.entryIDs[1])
					local name, desc
					if entry and T.GetEntryInfo and T.GetDefinitionInfo then
						local e = T.GetEntryInfo(config, entry)
						local d = e and e.definitionID and T.GetDefinitionInfo(e.definitionID)
						name = d and (d.overrideName or SpellName(d.spellID))
						if T.GetTraitDescription then
							local ok, txt = pcall(T.GetTraitDescription, entry, math.max(rank, 1))
							if ok and type(txt) == "string" and txt ~= "" then desc = txt end
						end
						if not desc and d and d.spellID and C_Spell and C_Spell.GetSpellDescription then
							local ok, txt = pcall(C_Spell.GetSpellDescription, d.spellID)
							if ok and type(txt) == "string" and txt ~= "" then desc = txt end
						end
					end
					nodes[#nodes + 1] = { name = name or ("node " .. nodeID), rank = rank, max = n.maxRanks, x = x, y = n.posY,
						sub = n.subTreeID, desc = desc and desc:gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""):gsub("%s+", " "):sub(1, 300) }
				end
			end
		end
	end
	-- tree names: the class's specializations in order (Arms, Fury, Protection for a Warrior)
	local specs = {}
	local SI = C_SpecializationInfo
	local count = (GetNumSpecializations and GetNumSpecializations()) or 0
	local getSpec = (SI and SI.GetSpecializationInfo) or GetSpecializationInfo
	for i = 1, getSpec and count or 0 do
		local ok, _, name = pcall(getSpec, i)
		if ok and type(name) == "string" then specs[#specs + 1] = name end
	end
	local nTrees = (#specs >= 2 and #specs) or 3 -- classic-style classes have three trees
	local out = {}
	for i = 1, nTrees do out[i] = { name = specs[i] or ("Tree " .. i .. " (left to right)"), spent = 0, list = {} } end
	local width = (maxX > minX) and (maxX - minX) or 1
	table.sort(nodes, function(a, b) if a.y ~= b.y then return (a.y or 0) < (b.y or 0) end return a.x < b.x end)
	-- row number (1 = top) from distinct vertical positions
	local ys, rowOf = {}, {}
	for _, n in ipairs(nodes) do if n.y and not rowOf[n.y] then rowOf[n.y] = true; ys[#ys + 1] = n.y end end
	table.sort(ys)
	for i, y in ipairs(ys) do rowOf[y] = i end
	for _, n in ipairs(nodes) do
		local i = math.min(nTrees, math.floor((n.x - minX) / width * nTrees) + 1)
		local t = out[i]
		local row = n.y and rowOf[n.y]
		if n.rank > 0 then
			t.spent = t.spent + n.rank
			t.list[#t.list + 1] = { name = n.name, rank = n.rank, max = n.max, row = row, desc = n.desc }
		else
			t.open = t.open or {}
			t.open[#t.open + 1] = { name = n.name, max = n.max, row = row, desc = n.desc }
		end
	end
	return out
end

-- When ReadTalents finds nothing: record which talent functions this client has, so support can be added.
local function ProbeTalentAPI()
	local out = { globals = {}, namespaces = {} }
	for _, n in ipairs({ "GetNumTalentTabs", "GetTalentTabInfo", "GetNumTalents", "GetTalentInfo", "GetActiveTalentGroup",
		"GetNumTalentGroups", "UnitCharacterPoints", "GetUnspentTalentPoints", "GetTalentInfoByID", "GetTalentTierInfo" }) do
		if _G[n] ~= nil then out.globals[#out.globals + 1] = n .. ":" .. type(_G[n]) end
	end
	if GetNumTalentTabs then out.numTabs = GetNumTalentTabs() end
	for k, v in pairs(_G) do
		if type(k) == "string" and type(v) == "table" and k:match("^C_") and (k:find("Talent") or k:find("Spec") or k:find("Trait")) then
			local fns = {}
			for fk, fv in pairs(v) do if type(fv) == "function" then fns[#fns + 1] = fk end end
			table.sort(fns)
			out.namespaces[k] = table.concat(fns, ",")
		end
	end
	return out
end

-- Guild roster, for planning group runs: who's in the guild, level, class, rank, zone, last seen.
-- Kept in SavedVariables for the player's own agent; never added to the [copy] report.
local function RequestGuildRoster()
	if C_GuildInfo and C_GuildInfo.GuildRoster then pcall(C_GuildInfo.GuildRoster)
	elseif GuildRoster then pcall(GuildRoster) end
end

function WL:SaveGuild()
	if not (self.char and IsInGuild and IsInGuild() and GetNumGuildMembers and GetGuildRosterInfo) then return end
	local total = GetNumGuildMembers() or 0
	if total == 0 then return end
	local members = {}
	for i = 1, total do
		local name, rank, _, level, class, zone, note, _, online = GetGuildRosterInfo(i)
		if name then
			local m = { name = name:gsub("%-$", ""), rank = rank, level = level, class = class, zone = zone,
				online = online and true or false }
			if note and note ~= "" then m.note = note end
			if not online and GetGuildRosterLastOnline then
				local y, mo, d, h = GetGuildRosterLastOnline(i)
				if y then m.lastDays = (y or 0) * 365 + (mo or 0) * 30 + (d or 0) + ((h or 0) >= 12 and 1 or 0) end
			end
			members[#members + 1] = m
		end
	end
	self.char.guild = { t = time(), name = GetGuildInfo and GetGuildInfo("player") or nil, members = members }
end

local SLOT_NAMES = { "Head", "Neck", "Shoulder", "Shirt", "Chest", "Waist", "Legs", "Feet", "Wrist", "Hands",
	"Finger1", "Finger2", "Trinket1", "Trinket2", "Back", "MainHand", "OffHand", "Ranged", "Tabard" }

local function ReadEquipment()
	local out = {}
	for slot = 1, 19 do
		local link = GetInventoryItemLink("player", slot)
		if link then
			local d = ItemDetail(link)
			d.equipSlot = SLOT_NAMES[slot]
			out[#out + 1] = d
		end
	end
	return out
end

-- The game's own equipment sets (read only): name and the item in each slot, so the AI can say
-- when a saved set no longer matches its recommendation.
local function ReadEquipSets()
	local E = C_EquipmentSet
	if not (E and E.GetEquipmentSetIDs and E.GetEquipmentSetInfo) then return nil end
	local out = {}
	for _, sid in ipairs(E.GetEquipmentSetIDs() or {}) do
		local name, _, _, isEquipped, _, _, _, numLost = E.GetEquipmentSetInfo(sid)
		if name then
			local e = { name = name, equipped = isEquipped and true or false, lost = numLost }
			local ids = E.GetItemIDs and E.GetItemIDs(sid)
			if type(ids) == "table" then
				e.items = {}
				for slot, iid in pairs(ids) do
					if type(iid) == "number" and iid > 0 and SLOT_NAMES[slot] then e.items[SLOT_NAMES[slot]] = iid end
				end
			end
			out[#out + 1] = e
		end
	end
	return out
end

local function ReadCompleted()
	local ids = {}
	if C_QuestLog and C_QuestLog.GetAllCompletedQuestIDs then
		ids = C_QuestLog.GetAllCompletedQuestIDs() or {}
	elseif GetQuestsCompleted then
		for id in pairs(GetQuestsCompleted() or {}) do ids[#ids + 1] = id end
	end
	table.sort(ids)
	return ids
end

local function PlayerMap()
	if not (C_Map and C_Map.GetBestMapForUnit) then return nil end
	local mapID = C_Map.GetBestMapForUnit("player")
	local x, y
	if mapID and C_Map.GetPlayerMapPosition then
		local ok, pos = pcall(C_Map.GetPlayerMapPosition, mapID, "player")
		if ok and pos then x, y = pos:GetXY() end
	end
	return mapID, x, y
end

-- Vendor stock and prices, recorded when the player opens a merchant window. Account-wide
-- (a vendor sells the same to every character), keyed by NPC name and zone. Read only.
local function MerchantItem(i)
	if C_MerchantFrame and C_MerchantFrame.GetItemInfo then
		local ok, info = pcall(C_MerchantFrame.GetItemInfo, i)
		if ok and type(info) == "table" then
			return info.name, info.price, info.stackCount, info.numAvailable, info.isUsable, info.hasExtendedCost
		end
	end
	if GetMerchantItemInfo then
		local name, _, price, quantity, numAvailable, _, isUsable, extendedCost = GetMerchantItemInfo(i)
		return name, price, quantity, numAvailable, isUsable, extendedCost
	end
end

function WL:SaveMerchant()
	if not (GetMerchantNumItems and UnitName) then return end
	local npc = UnitName("npc")
	if not npc then return end
	local okN, num = pcall(GetMerchantNumItems)
	if not okN or not num or num == 0 then return end
	local items = {}
	for i = 1, num do
		local name, price, stack, avail, usable, ext = MerchantItem(i)
		local link = GetMerchantItemLink and GetMerchantItemLink(i)
		if name or link then
			local d = link and ItemDetail(link) or { name = name }
			d.name = d.name or name
			d.price = price          -- copper for one purchase
			if stack and stack > 1 then d.stack = stack end
			if avail and avail >= 0 then d.limited = avail end -- limited stock left
			if usable == false then d.unusable = true end   -- shown in red for this character
			if ext then d.altCost = true end                -- also costs tokens/items
			if link then d.ah, d.ahAge = AHPrice(link, d.id) end -- for vendor-to-AH flips
			items[#items + 1] = d
		end
	end
	local mapID, x, y = PlayerMap()
	local zone = (GetZoneText and GetZoneText()) or "?"
	WowLinkDB.vendors = WowLinkDB.vendors or {}
	WowLinkDB.vendors[npc .. " @ " .. zone] = {
		npc = npc, zone = zone, subzone = GetSubZoneText and GetSubZoneText() or nil,
		map = mapID, x = x and math.floor(x * 1000 + 0.5) / 10, y = y and math.floor(y * 1000 + 0.5) / 10,
		t = time(), by = self.key, items = items }
end

-- On each sync, re-read Auctionator for everything already recorded (vendor stock, every
-- character's recipes and reagents), so a fresh AH scan reprices flips and crafts without
-- revisiting vendors or reopening profession windows. A missing price keeps the old one.
function WL:RefreshPrices()
	if not (Auctionator and Auctionator.API and Auctionator.API.v1) or not WowLinkDB then return end
	local done = {}
	local function price(id)
		if not id or done[id] ~= nil then return done[id] end
		local p, a = AHPrice(nil, id)
		done[id] = p and { p, a } or false
		return done[id]
	end
	for _, v in pairs(WowLinkDB.vendors or {}) do
		for _, x in ipairs(v.items or {}) do
			if x.id and x.bind ~= "BoP" then
				local r = price(x.id)
				if r then x.ah, x.ahAge = r[1], r[2] end
			end
		end
	end
	for _, c in pairs(WowLinkDB.chars or {}) do
		for _, prof in pairs(type(c.recipes) == "table" and c.recipes or {}) do
			for _, r in ipairs(prof.list or {}) do
				price(r.id)
				for _, rg in ipairs(r.reagents or {}) do price(rg.id) end
			end
		end
	end
end

-- Per-city AH books. Auctionator keeps one price per item, so a visit to a neutral AH
-- overwrites the faction AH's price. WowLink reads Auctionator for every known item when the
-- AH opens and again when it closes; whatever changed (or became seen today) in between was
-- seen at this AH, and goes into WowLinkDB.ahPrices[city]. Items WowLink has never priced
-- (no vendor, recipe or bag record) aren't tracked.
local NEUTRAL_AH = { ["Booty Bay"] = true, ["Gadgetzan"] = true, ["Everlook"] = true }

-- Neutral if the auctioneer isn't of the player's faction (goblins report none), which also
-- catches neutral auctioneers outside the known towns; else by town name.
function WL:AHCity()
	local sub = GetSubZoneText and GetSubZoneText() or ""
	local zone = GetZoneText and GetZoneText() or ""
	local neutral = NEUTRAL_AH[sub] or NEUTRAL_AH[zone] or false
	if not neutral and UnitExists and UnitFactionGroup then
		local okE, exists = pcall(UnitExists, "npc")
		if okE and exists then
			local okN, npcF = pcall(UnitFactionGroup, "npc")
			local okP, myF = pcall(UnitFactionGroup, "player")
			if okN and okP and myF and npcF ~= myF then neutral = true end
		end
	end
	if neutral then
		if NEUTRAL_AH[zone] then return zone, true end
		return (sub ~= "" and sub or zone ~= "" and zone or "?"), true
	end
	return zone ~= "" and zone or (sub ~= "" and sub or "?"), false
end

local function ReadAHBook(extra)
	if not (Auctionator and Auctionator.API and Auctionator.API.v1) or not WowLinkDB then return nil end
	local ids = {}
	for id in pairs(extra or {}) do ids[id] = true end
	for id in pairs(WowLinkDB.prices or {}) do ids[tonumber(id) or id] = true end
	for _, v in pairs(WowLinkDB.vendors or {}) do
		for _, x in ipairs(v.items or {}) do if x.id then ids[x.id] = true end end
	end
	for _, c in pairs(WowLinkDB.chars or {}) do
		for _, prof in pairs(type(c.recipes) == "table" and c.recipes or {}) do
			for _, r in ipairs(prof.list or {}) do
				if r.id then ids[r.id] = true end
				for _, rg in ipairs(r.reagents or {}) do if rg.id then ids[rg.id] = true end end
			end
		end
	end
	local book = {}
	for id in pairs(ids) do
		if type(id) == "number" then
			local p, a = RawAHPrice(nil, id)
			if p then book[id] = { p, a } end
		end
	end
	return book
end

function WL:AHOpened()
	local city, neutral = self:AHCity()
	self.ahSession = { city = city, neutral = neutral, before = ReadAHBook() or {}, seen = {} }
end

-- Items shown in AH results while the window is open were seen at this AH even when their
-- price didn't change; a full (replicate) scan sees everything listed.
function WL:AHResults(event, a1)
	local s = self.ahSession
	if not s then return end
	local function add(id) if type(id) == "number" then s.seen[id] = true end end
	local function addResults(list)
		for _, r in ipairs(type(list) == "table" and list or {}) do add(r.itemKey and r.itemKey.itemID) end
	end
	if event == "REPLICATE_ITEM_LIST_UPDATE" then
		s.full = true
	elseif event == "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED" then
		if C_AuctionHouse and C_AuctionHouse.GetBrowseResults then addResults(C_AuctionHouse.GetBrowseResults()) end
	elseif event == "AUCTION_HOUSE_BROWSE_RESULTS_ADDED" then
		addResults(a1)
	elseif event == "COMMODITY_SEARCH_RESULTS_UPDATED" then
		add(a1)
	elseif event == "ITEM_SEARCH_RESULTS_UPDATED" then
		add(type(a1) == "table" and a1.itemID)
	elseif event == "AUCTION_ITEM_LIST_UPDATE" and GetNumAuctionItems and GetAuctionItemLink then
		local n = GetNumAuctionItems("list") or 0
		if n > 1000 then s.full = true; return end -- a classic getAll scan
		for i = 1, n do
			local link = GetAuctionItemLink("list", i)
			add(link and tonumber(link:match("item:(%d+)")))
		end
	end
end

function WL:AHClosed()
	local s = self.ahSession
	self.ahSession = nil
	if not s then return end
	local after = ReadAHBook(s.seen)
	if not after then return end
	WowLinkDB.ahPrices = WowLinkDB.ahPrices or {}
	local book = WowLinkDB.ahPrices[s.city] or {}
	WowLinkDB.ahPrices[s.city] = book
	local now, n = time(), 0
	for id, x in pairs(after) do
		local b = s.before[id]
		if not b or b[1] ~= x[1] or (x[2] == 0 and (b[2] or 1) > 0) or s.seen[id] or (s.full and x[2] == 0) then
			book[id] = { p = x[1], t = now }
			n = n + 1
		end
	end
	WowLinkDB.ahCities = WowLinkDB.ahCities or {}
	local info = WowLinkDB.ahCities[s.city] or {}
	info.neutral, info.faction, info.t = s.neutral, UnitFactionGroup and UnitFactionGroup("player") or nil, now
	info.last = n
	WowLinkDB.ahCities[s.city] = info
end

-- Gathering nodes: where the player mines ore or picks herbs, recorded when the gather cast
-- succeeds (the player is standing at the node). Account-wide, keyed by map and node name;
-- nearby spots merge. Minimap tracking blips (Find Minerals) can't be read by addons.
local GATHER_NAMES = { ["Mining"] = "mining", ["Herb Gathering"] = "herb" }
local GATHER_IDS = { [2575] = "mining", [2576] = "mining", [3564] = "mining", [10248] = "mining",
	[2366] = "herb", [2368] = "herb", [3570] = "herb", [11993] = "herb" }
local function SpellName(id)
	if C_Spell and C_Spell.GetSpellName then
		local ok, n = pcall(C_Spell.GetSpellName, id)
		if ok and n then return n end
	end
	if GetSpellInfo then
		local ok, n = pcall(GetSpellInfo, id)
		if ok then return n end
	end
end

function WL:GatherSent(unit, a2, a3, a4)
	self.gatherPending = nil
	if unit ~= "player" then return end
	local target, spell, id, guid
	if type(a4) == "number" then -- modern: unit, target, castGUID, spellID
		target, guid, id = a2, a3, a4
		spell = SpellName(id)
	else                         -- classic: unit, spell, rank, target
		spell, target = a2, a4
	end
	local kind = (id and GATHER_IDS[id]) or GATHER_NAMES[spell or ""]
	if not kind or type(target) ~= "string" or target == "" then return end
	self.gatherPending = { kind = kind, node = target, guid = guid, t = time() }
end

function WL:GatherDone(unit, a2)
	local p = self.gatherPending
	if unit ~= "player" or not p then return end
	if p.guid and a2 ~= p.guid then return end -- modern: unit, castGUID, spellID
	self.gatherPending = nil
	if time() - p.t > 30 then return end
	local mapID, x, y = PlayerMap()
	if not mapID or not x or not y then return end
	x, y = math.floor(x * 1000 + 0.5) / 10, math.floor(y * 1000 + 0.5) / 10
	WowLinkDB.nodes = WowLinkDB.nodes or {}
	local key = mapID .. ":" .. p.node
	local rec = WowLinkDB.nodes[key]
	if not rec then
		rec = { kind = p.kind, node = p.node, map = mapID, zone = GetZoneText and GetZoneText() or nil, spots = {} }
		WowLinkDB.nodes[key] = rec
	end
	for _, s in ipairs(rec.spots) do
		if math.abs(s.x - x) < 1 and math.abs(s.y - y) < 1 then
			s.n = (s.n or 1) + 1; s.t = time()
			return
		end
	end
	rec.spots[#rec.spots + 1] = { x = x, y = y, n = 1, t = time(), by = self.key,
		sub = GetSubZoneText and GetSubZoneText() ~= "" and GetSubZoneText() or nil }
end

-- Quest givers and turn-ins: who the player talked to, and where they stood, when a quest was
-- accepted or handed in. Account-wide, keyed by quest ID, so a goal can point at the right NPC
-- with coordinates seen in game. The quest window's NPC is remembered while the window is open,
-- because the "npc" unit can be gone by the time QUEST_ACCEPTED or QUEST_TURNED_IN fires. Read only.
local QUEST_NPC_TTL = 60

-- "Creature-0-server-instance-zone-npcID-spawn" -> npcID, "Creature"
local function NpcID(guid)
	if type(guid) ~= "string" then return nil end
	local kind, id = guid:match("^(%a+)%-%d+%-%d+%-%d+%-%d+%-(%d+)%-")
	return tonumber(id), kind
end

local function Coord(v) return v and math.floor(v * 1000 + 0.5) / 10 end

-- Who the quest window belongs to now, or nil. Quests from items or shared by a party member
-- have no NPC (the unit is the player or another player).
local function ReadQuestNPC()
	local name = UnitName and UnitName("npc")
	if not name then return nil end
	local id, kind = NpcID(UnitGUID and UnitGUID("npc"))
	if kind ~= "Creature" and kind ~= "GameObject" and kind ~= "Vehicle" then return nil end
	local mapID, x, y = PlayerMap()
	return { npc = name, npcId = id, object = kind == "GameObject" or nil, map = mapID, x = Coord(x), y = Coord(y),
		zone = GetZoneText and GetZoneText() or nil,
		sub = GetSubZoneText and GetSubZoneText() ~= "" and GetSubZoneText() or nil, t = time() }
end

function WL:SeeQuestNPC()
	local n = ReadQuestNPC()
	if n then self.questNPC = n end
end

function WL:RecordQuestNPC(id, role)
	id = tonumber(id)
	if not id or not WowLinkDB then return end
	local n = ReadQuestNPC()
	local seen = self.questNPC
	self.questNPC = nil -- one use: each quest window records its NPC again, an item's quest has none
	if not n and seen and time() - (seen.t or 0) <= QUEST_NPC_TTL then n = seen end
	if not n then
		-- no NPC (an item, a shared quest, an area): keep where it happened, without a name
		local mapID, x, y = PlayerMap()
		n = { map = mapID, x = Coord(x), y = Coord(y), zone = GetZoneText and GetZoneText() or nil,
			sub = GetSubZoneText and GetSubZoneText() ~= "" and GetSubZoneText() or nil, noNpc = true }
	end
	local rec = {}
	for k, v in pairs(n) do rec[k] = v end
	rec.t, rec.by = time(), self.key
	WowLinkDB.quests = WowLinkDB.quests or {}
	local q = WowLinkDB.quests[id] or {}
	local title = QuestTitle(id)
	if title and not title:find("^quest %d+$") then q.name = title end
	q[role] = rec
	WowLinkDB.quests[id] = q
end

-- Dungeon and raid runs: when the player enters and leaves an instance, who was in the group,
-- boss kills and wipes (ENCOUNTER_END, where the client sends it) and deaths. Per character.
-- Leaving and coming back within RUN_RESUME seconds (a corpse run, a reload) continues the run.
local RUN_RESUME, RUNS_MAX = 1800, 60

local function GroupMembers()
	local out = {}
	local raid = IsInRaid and IsInRaid()
	local n = (GetNumGroupMembers and GetNumGroupMembers()) or (GetNumPartyMembers and GetNumPartyMembers()) or 0
	if n == 0 then return out end
	local prefix, count = "party", math.min(n, 4)
	if raid then prefix, count = "raid", n end
	for i = 1, count do
		local u = prefix .. i
		local name = UnitName and UnitName(u)
		if name and name ~= (UnitName("player")) then
			local class
			if UnitClass then class = select(2, UnitClass(u)) end
			out[#out + 1] = { name = name, level = UnitLevel and UnitLevel(u) or nil, class = class }
		end
	end
	return out
end

local function MergeGroup(run)
	run.group = run.group or {}
	local have = {}
	for _, m in ipairs(run.group) do have[m.name] = m end
	for _, m in ipairs(GroupMembers()) do
		if have[m.name] then
			have[m.name].level = m.level or have[m.name].level
		else
			run.group[#run.group + 1] = m
		end
	end
end

function WL:CloseRun()
	local c = self.char
	local run = c and c.run
	if not run then return end
	c.run = nil
	c.runs = c.runs or {}
	table.insert(c.runs, run)
	while #c.runs > RUNS_MAX do table.remove(c.runs, 1) end
end

function WL:CheckInstance()
	local c = self.char
	if not c then return end
	local inside, kind = false, nil
	if IsInInstance then inside, kind = IsInInstance() end
	local run = c.run
	if not inside or (kind ~= "party" and kind ~= "raid") then
		if run and not run.left then run.left = time() end
		if run and time() - run.left > RUN_RESUME then self:CloseRun() end
		return
	end
	local name, _, diffID, diffName, maxPlayers, _, _, instID
	if GetInstanceInfo then name, _, diffID, diffName, maxPlayers, _, _, instID = GetInstanceInfo() end
	name = name or (GetRealZoneText and GetRealZoneText()) or GetZoneText()
	if run and run.name == name and time() - (run.left or run.last or run.t) <= RUN_RESUME then
		run.left, run.last = nil, time() -- back in (or a reload): same run
		MergeGroup(run)
		return
	end
	if run then self:CloseRun() end
	run = { name = name, kind = kind, difficulty = diffName ~= "" and diffName or nil, size = maxPlayers,
		instance = instID, t = time(), level = UnitLevel("player"), bosses = {}, deaths = 0 }
	MergeGroup(run)
	c.run = run
	self:Log("Entered dungeon: " .. tostring(name))
end

function WL:EncounterEnd(id, name, _, _, success)
	local run = self.char and self.char.run
	if not run or run.left then return end
	run.bosses = run.bosses or {}
	run.bosses[#run.bosses + 1] = { id = id, name = name, t = time(), kill = success == 1 or success == true or nil }
	run.last = time()
	MergeGroup(run)
	if success == 1 or success == true then self:Log("Killed " .. tostring(name)) end
end

-- Trainer lists (class and profession trainers), recorded when the trainer window opens.
-- What's available depends on the character, so each record notes who looked. The list
-- follows the window's filters (available / unavailable / already known).
local TRAINER_STATE = { available = "available", unavailable = "unavailable", used = "known" }
function WL:SaveTrainer()
	if not (GetNumTrainerServices and GetTrainerServiceInfo and UnitName) then return end
	local npc = UnitName("npc")
	if not npc then return end
	local okN, num = pcall(GetNumTrainerServices)
	if not okN or not num or num == 0 then return end
	local list, header = {}, nil
	for i = 1, num do
		-- Classic returns name, rank, type; other clients (Forever) return name, type, icon:
		-- take the type and rank from whichever string returns they turn out to be.
		local vals = { GetTrainerServiceInfo(i) }
		local name, rank, kind = vals[1], nil, nil
		for j = 2, 5 do
			local v = vals[j]
			if type(v) == "string" then
				if TRAINER_STATE[v] or v == "header" then kind = kind or v
				elseif v ~= "" then rank = rank or v end
			end
		end
		if kind == "header" then
			header = name
		elseif name then
			local e = { name = name, rank = (rank and rank ~= "") and rank or nil, state = TRAINER_STATE[kind] or kind, group = header }
			if GetTrainerServiceCost then
				local cost = GetTrainerServiceCost(i)
				if cost and cost > 0 then e.cost = cost end
			end
			if GetTrainerServiceLevelReq then
				local lvl = GetTrainerServiceLevelReq(i)
				if lvl and lvl > 0 then e.level = lvl end
			end
			if GetTrainerServiceSkillReq then
				local sk, sr = GetTrainerServiceSkillReq(i)
				if sk and sk ~= "" then e.skill, e.skillRank = sk, sr end
			end
			list[#list + 1] = e
		end
	end
	local mapID, x, y = PlayerMap()
	local zone = (GetZoneText and GetZoneText()) or "?"
	WowLinkDB.trainers = WowLinkDB.trainers or {}
	WowLinkDB.trainers[npc .. " @ " .. zone] = {
		npc = npc, zone = zone, subzone = GetSubZoneText and GetSubZoneText() or nil,
		map = mapID, x = x and math.floor(x * 1000 + 0.5) / 10, y = y and math.floor(y * 1000 + 0.5) / 10,
		t = time(), by = self.key, level = UnitLevel and UnitLevel("player"), list = list }
end

local function QuestIDsInLog()
	local set = {}
	for _, q in ipairs(ReadQuestLog()) do if q.id then set[q.id] = true end end
	return set
end

------------------------------------------------------------------------
-- Snapshot (written to SavedVariables on /reload and logout)
------------------------------------------------------------------------

function WL:Snapshot()
	if not self.char then return end
	local s = {}
	s.t = time()
	s.name = UnitName("player")
	s.realm = GetRealmName()
	s.level = UnitLevel("player")
	s.class = UnitClass("player")
	s.race = UnitRace("player")
	s.sex = ({ "unknown", "male", "female" })[UnitSex("player") or 1]
	s.xp, s.xpMax = UnitXP("player"), UnitXPMax("player")
	s.rested = GetXPExhaustion and GetXPExhaustion() or 0
	s.money = GetMoney()
	s.zone, s.subzone = GetZoneText(), GetSubZoneText()
	s.hearth = GetBindLocation and GetBindLocation() or nil
	if UnitCharacterPoints then s.talentPoints = UnitCharacterPoints("player") end
	local mapID, x, y = PlayerMap()
	if mapID then
		s.mapID = mapID
		local mi = MapInfo(mapID)
		s.mapName = mi and mi.name
		local parent = mi and mi.parentMapID and MapInfo(mi.parentMapID)
		s.parentMap = parent and parent.name
		if x then s.x, s.y = math.floor(x * 1000 + 0.5) / 10, math.floor(y * 1000 + 0.5) / 10 end
	end
	s.dead = UnitIsDeadOrGhost("player") and true or false
	s.inGroup = IsInGroup and IsInGroup() or false
	local function safe(fn) local ok, v = pcall(fn); if ok then return v end; return nil end
	s.quests = safe(ReadQuestLog)
	s.skills = safe(ReadSkills)
	if WL.skillInfoKeys then s.skillInfoKeys = WL.skillInfoKeys end
	s.skillInfoRaw = WL.skillInfoRaw
	local hasWeapons = false
	for _, x in ipairs(s.skills or {}) do
		if x.cat and x.cat ~= "Professions" and x.cat ~= "Secondary Skills" then hasWeapons = true end
	end
	if not hasWeapons then s.skillAPI = safe(WL.ProbeSkillAPI) end
	s.equipment = safe(ReadEquipment)
	s.equipSets = safe(ReadEquipSets)
	s.talents = safe(ReadTalents) or safe(ReadTalentsTraits)
	if not s.talents then s.talentAPI = safe(ProbeTalentAPI) end
	pcall(self.SaveGuild, self)
	s.bags = safe(ReadBags)
	s.bagFrames = safe(function() return ReadContainerFrames(BagIDs("bags")) end)
	pcall(self.RefreshPrices, self)
	s.completedQuests = safe(ReadCompleted)
	-- On some logouts (disconnects, quitting mid-load) the client answers with
	-- blanks: no gear, 0 XP to level, 0 money. Keep the last good snapshot then.
	local old = self.char.snapshot
	local empty = (not s.equipment or next(s.equipment) == nil) and (s.xpMax or 0) == 0
	if empty and old and old.equipment and next(old.equipment) ~= nil then
		self.char.snapshotSkipped = time() -- so wl.py can say the snapshot it shows is older than this save
		return
	end
	self.char.snapshot = s
	self.char.snapshotSkipped = nil
end

------------------------------------------------------------------------
-- Journal and notes
------------------------------------------------------------------------

function WL:Log(text)
	local c = self.char
	if not c then return end
	c.journal = c.journal or {}
	table.insert(c.journal, { t = time(), lvl = UnitLevel("player"), zone = GetZoneText(), e = text })
	while #c.journal > JOURNAL_MAX do table.remove(c.journal, 1) end
end

local LOOT_MAX = 150

function WL:RecordLoot(msg)
	-- enUS self-loot lines: "You receive loot: ...", "You receive item: ...", "You create: ..."
	if type(msg) ~= "string" or not msg:find("^You ") then return end
	local link = msg:match("|c%x+|Hitem:.-|h%[.-%]|h|r") or msg:match("|Hitem:.-|h%[.-%]|h")
	if not link then return end
	local d = ItemDetail(link)
	d.n = tonumber(msg:match("|rx(%d+)") or msg:match("x(%d+)%.?$")) or 1
	d.t = time()
	d.zone = GetZoneText()
	d.ah, d.ahAge = AHPrice(link, d.id)
	local c = self.char
	c.loot = c.loot or {}
	table.insert(c.loot, d)
	while #c.loot > LOOT_MAX do table.remove(c.loot, 1) end
	if d.slot and (d.q or 0) >= 2 then self:Log("Looted " .. (d.name or "?") .. " (ilvl " .. tostring(d.ilvl) .. ")") end
end

-- "Your skill in Axes has increased to 184." Clients without GetSkillLineInfo (Forever) list only
-- professions, so weapon and defense skills come from these messages instead.
local skillUpPat
function WL:RecordSkillUp(msg)
	if type(msg) ~= "string" then return end
	if not skillUpPat then
		local tmpl = type(SKILL_RANK_UP) == "string" and SKILL_RANK_UP or "Your skill in %s has increased to %d."
		skillUpPat = "^" .. tmpl:gsub("[%(%)%.%+%-%*%?%[%]%^%$]", "%%%0"):gsub("%%%d?%$?s", "(.+)"):gsub("%%%d?%$?d", "(%%d+)") .. "$"
	end
	local name, rank = msg:match(skillUpPat)
	rank = tonumber(rank)
	if not (name and rank) then return end
	local c = self.char
	if not c then return end
	c.skillUps = c.skillUps or {}
	c.skillUps[name] = { rank = rank, t = time() }
end

-- When only professions are readable: list skill-related functions, so weapon skill support can be added.
function WL.ProbeSkillAPI()
	local out = {}
	for k, v in pairs(_G) do
		if type(k) == "string" then
			if type(v) == "function" and k:find("Skill") and not k:find("^TradeSkill") then
				out[#out + 1] = k
			elseif type(v) == "table" and k:match("^C_") and k:find("Skill") and not k:find("TradeSkill") then
				for fk, fv in pairs(v) do if type(fv) == "function" then out[#out + 1] = k .. "." .. fk end end
			end
		end
	end
	table.sort(out)
	while #out > 80 do table.remove(out) end
	return out
end

function WL:ApplyLogging()
	-- Blizzard's own /chatlog and /combatlog: the game streams these to Logs\ itself.
	if LoggingChat then pcall(LoggingChat, WowLinkDB.chatlog ~= false) end
	if LoggingCombat then pcall(LoggingCombat, WowLinkDB.combatlog ~= false) end
end

function WL:AddNote(text)
	local c = self.char
	c.notes = c.notes or {}
	table.insert(c.notes, { t = time(), text = text })
	while #c.notes > NOTES_MAX do table.remove(c.notes, 1) end
	Print("Note saved for your AI (sends on next /wl sync).")
end

------------------------------------------------------------------------
-- Goal
------------------------------------------------------------------------

-- Find this character's entry in a table keyed "Name-Realm" or "Name".
function WL:MyEntry(t)
	if type(t) ~= "table" or not self.key then return nil end
	if t[self.key] then return t[self.key] end
	local lkey, lname = self.key:lower(), (UnitName("player") or ""):lower()
	for k, v in pairs(t) do
		if type(k) == "string" then
			local lk = k:lower()
			if lk == lkey or lk == lname or lk:match("^[^-]+") == lname then return v end
		end
	end
end

-- Goals live in named slots ("quest", "craft", ...), one shown at a time; the player switches
-- with the tracker's mode link, /wl mode, or automatically (combat -> quest, resting -> craft).
-- Two sources per slot: Inbox.lua (written by tools/wl.py) and goals pasted in game (/wl paste).
-- Whichever was set most recently wins.
WL.DEFAULT_SLOT = "quest"
local function IsGoal(g) return type(g) == "table" and type(g.steps) == "table" end

function WL:Slots()
	local out = {}
	local e = self:MyEntry(_G.WowLink_Inbox)
	if type(e) == "table" then
		if type(e.slots) == "table" then
			for k, g in pairs(e.slots) do if type(k) == "string" and IsGoal(g) then out[k] = g end end
		elseif IsGoal(e) then
			out[e.slot or WL.DEFAULT_SLOT] = e
		end
	end
	local pasted = self.char and self.char.pasted
	if type(pasted) == "table" then
		for k, g in pairs(pasted) do
			if IsGoal(g) and (not out[k] or (g.updated or 0) >= (out[k].updated or 0)) then out[k] = g end
		end
	end
	return out
end

local SLOT_ORDER = { quest = 1, craft = 2 }
function WL:SlotNames(slots)
	local names = {}
	for k in pairs(slots or self:Slots()) do names[#names + 1] = k end
	table.sort(names, function(a, b)
		local oa, ob = SLOT_ORDER[a] or 99, SLOT_ORDER[b] or 99
		if oa ~= ob then return oa < ob end
		return a < b
	end)
	return names
end

-- The slot on show: the player's choice, or the first slot that has a goal.
function WL:ActiveSlot()
	local slots = self:Slots()
	local want = self.char and self.char.slot or WL.DEFAULT_SLOT
	if slots[want] then return want, slots end
	return self:SlotNames(slots)[1] or want, slots
end

function WL:Goal()
	local slot, slots = self:ActiveSlot()
	return slots[slot], slot
end

function WL:SetSlot(name, why)
	if not self.char or not name then return end
	local slots = self:Slots()
	if not slots[name] then
		if not why then Print("No " .. name .. " goal. Modes with a goal: " .. table.concat(self:SlotNames(slots), ", ")) end
		return
	end
	local cur = self:ActiveSlot()
	self.char.slot = name
	if cur == name then return end
	self.lastWaypoint = nil
	self:ClearWaypoint()
	self:SyncGoalState()
	self:Refresh(true)
	Print("Mode: |cffffd100" .. name .. "|r" .. (why and (" (" .. why .. ")") or ""))
end

function WL:CycleSlot()
	local names = self:SlotNames()
	if #names < 2 then Print("Only one goal right now. Ask your AI for a second one (e.g. a crafting goal)."); return end
	local cur = self:ActiveSlot()
	for i, n in ipairs(names) do
		if n == cur then self:SetSlot(names[i % #names + 1]); return end
	end
	self:SetSlot(names[1])
end

-- Opening a crafting profession's window shows the craft goal (not First Aid or Cooking).
local NOT_CRAFTING = { ["First Aid"] = true, ["Cooking"] = true, ["Fishing"] = true }
function WL:CraftWindowOpened()
	if WowLinkDB.autoMode == false then return end
	local prof
	if GetTradeSkillLine then prof = GetTradeSkillLine() end
	if (not prof or prof == "" or prof == "UNKNOWN") and C_TradeSkillUI and C_TradeSkillUI.GetBaseProfessionInfo then
		local ok, p = pcall(C_TradeSkillUI.GetBaseProfessionInfo)
		prof = ok and p and p.professionName
	end
	if prof and prof ~= "" and not NOT_CRAFTING[prof] and self:ActiveSlot() ~= "craft" then
		self:SetSlot("craft", prof)
	end
end

-- Auto mode: entering combat flips to "quest", starting to rest (inn or city) flips to "craft".
-- Combat is only watched while another mode is on show.
function WL:UpdateAutoWatch()
	if not self.eventFrame then return end
	local want = WowLinkDB.autoMode ~= false and self.char and self:ActiveSlot() ~= "quest" and self:Slots().quest ~= nil
	if want and not self.watchingCombat then
		pcall(self.eventFrame.RegisterEvent, self.eventFrame, "PLAYER_REGEN_DISABLED")
	elseif not want and self.watchingCombat then
		pcall(self.eventFrame.UnregisterEvent, self.eventFrame, "PLAYER_REGEN_DISABLED")
	end
	self.watchingCombat = want and true or false
end

-- c = { level, quest, questInLog, item, count, money, zone, skill, rank, flight }; all given must hold.
function WL:CheckMet(c)
	if type(c) ~= "table" then return false end
	if c.level and UnitLevel("player") < c.level then return false end
	if c.quest and not QuestDone(c.quest) then return false end
	if c.questInLog and not (self.inLog[c.questInLog] or QuestDone(c.questInLog)) then return false end
	if c.item and ItemCount(c.item) < (c.count or 1) then return false end
	if c.money and GetMoney() < c.money then return false end
	if c.skill and SkillRank(c.skill) < (c.rank or 1) then return false end
	if c.flight and not self:KnowsFlight(c.flight) then return false end
	if c.zone then
		if type(c.zone) == "number" then
			local id, hit = (PlayerMap()), false
			for _ = 1, 6 do
				if not id then break end
				if id == c.zone then hit = true; break end
				local mi = MapInfo(id)
				id = mi and mi.parentMapID
			end
			if not hit then return false end
		else
			local z = c.zone:lower()
			local names = { GetZoneText(), GetSubZoneText(), GetMinimapZoneText and GetMinimapZoneText() or "" }
			local hit = false
			for _, n in ipairs(names) do if n and n:lower() == z then hit = true end end
			if not hit then return false end
		end
	end
	return true
end

function WL:SyncGoalState()
	local g, slot = self:Goal()
	self.goal, self.slot = g, slot
	local c = self.char
	c.goalStates = c.goalStates or {}
	if not g then c.goalState = c.goalStates[slot]; self:UpdateAutoWatch(); return end
	local st = self:SlotState(slot, g)
	c.goalState = st -- the shown slot's progress (the rest of the addon reads this)
	self:UpdateAutoWatch()
end

-- A slot's progress record, made fresh (and announced) when the slot holds a new goal.
function WL:SlotState(slot, g)
	local c = self.char
	c.goalStates = c.goalStates or {}
	local st = c.goalStates[slot]
	if not st or st.id ~= g.id then
		st = { id = g.id, title = g.title, done = {}, received = time() }
		c.goalStates[slot] = st
		self:Log("New goal received: " .. tostring(g.title))
		Print("New goal: |cffffd100" .. tostring(g.title) .. "|r")
		if PlaySound and SOUNDKIT and SOUNDKIT.IG_QUEST_LIST_OPEN then pcall(PlaySound, SOUNDKIT.IG_QUEST_LIST_OPEN) end
	end
	st.title = g.title
	return st
end

-- Goals in slots not on show still tick their auto steps (a flight path learned while the
-- quest goal is showing counts for the travel goal).
function WL:EvaluateHidden()
	for slot, g in pairs(self:Slots()) do
		if slot ~= self.slot then
			local st = self:SlotState(slot, g)
			for i, s in ipairs(g.steps) do
				if st.done[i] == nil and s.check and self:CheckMet(s.check) then
					st.done[i] = { how = "auto", t = time() }
					self:Log(("Step %d done [%s]: %s"):format(i, slot, s.text or ""))
					Print(("|cff40ff40Step done|r [%s]: %s"):format(slot, s.text or ""))
				end
			end
		end
	end
end

function WL:Evaluate()
	local g = self.goal
	self.inLog = QuestIDsInLog()
	self:EvaluateHidden()
	if not g then self.current = nil; return end
	local st = self.char.goalState
	for i, s in ipairs(g.steps) do
		-- done[i]: nil = open (auto allowed), table = done, false = unticked by player (auto off)
		if st.done[i] == nil and s.check and self:CheckMet(s.check) then
			st.done[i] = { how = "auto", t = time() }
			self:Log(("Step %d done: %s"):format(i, s.text or ""))
			Print("|cff40ff40Step done:|r " .. (s.text or ""))
		end
	end
	local cur
	for i = 1, #g.steps do
		if not st.done[i] then cur = i; break end
	end
	self.current = cur
	if cur then
		st.completed = nil
	elseif not st.completed then
		st.completed = time()
		self:Log("Goal complete: " .. tostring(g.title))
		Print("|cffffd100Goal complete:|r " .. tostring(g.title) .. ". Tell your AI, then /wl sync for the next one.")
		if PlaySound and SOUNDKIT and SOUNDKIT.UI_QUEST_ROLLING_FORWARD_01 then pcall(PlaySound, SOUNDKIT.UI_QUEST_ROLLING_FORWARD_01) end
	end
	-- When the current step changes, point at its waypoint, or take down the old one
	-- so the arrow never leads to a finished step.
	local wpKey = (cur and (tostring(g.id) .. ":" .. cur)) or "none"
	if wpKey ~= self.lastWaypoint then
		self.lastWaypoint = wpKey
		if cur and WowLinkDB.autoWaypoint ~= false and self:StepWaypoint(g.steps[cur]) then
			self:SetWaypoint(g.steps[cur])
		else
			self:ClearWaypoint()
		end
	end
end

function WL:ToggleStep(i)
	local g, st = self.goal, self.char and self.char.goalState
	if not (g and st and g.steps[i]) then return end
	if st.done[i] then
		st.done[i] = false
		self:Log(("Step %d unticked by player: %s"):format(i, g.steps[i].text or ""))
	else
		st.done[i] = { how = "manual", t = time() }
		self:Log(("Step %d ticked by player: %s"):format(i, g.steps[i].text or ""))
	end
	self:Refresh(true)
end

-- TomTom (optional addon): a GPS-style arrow. Used when it's loaded, unless /wl tomtom turns it off.
function WL:UseTomTom()
	return TomTom and TomTom.AddWaypoint and WowLinkDB.tomtom ~= false
end

-- Remove only the waypoints WowLink placed; never touch the player's own.
function WL:ClearWaypoint()
	if self.ttUID and TomTom and TomTom.RemoveWaypoint then pcall(TomTom.RemoveWaypoint, TomTom, self.ttUID) end
	self.ttUID = nil
	if self.mapPin and C_Map and C_Map.ClearUserWaypoint then
		local cur = C_Map.GetUserWaypoint and C_Map.GetUserWaypoint()
		local p = self.mapPin
		if not cur or (cur.uiMapID == p.map and cur.position and math.abs(cur.position.x - p.x) < 1e-4
			and math.abs(cur.position.y - p.y) < 1e-4) then
			pcall(C_Map.ClearUserWaypoint)
		end
	end
	self.mapPin = nil
end

function WL:SetWaypoint(step)
	local w = self:StepWaypoint(step)
	if not w then Print("That step has no waypoint."); return end
	self:ClearWaypoint()
	local x, y = w.x / 100, w.y / 100
	local label = w.label or step.text or "WowLink"
	local how
	if self:UseTomTom() then
		local ok, uid = pcall(TomTom.AddWaypoint, TomTom, w.map, x, y, { title = label, from = "WowLink",
			persistent = false, minimap = true, world = true, crazy = true, silent = true })
		if ok and uid then self.ttUID = uid; how = "TomTom arrow" end
	end
	if not how and C_Map and C_Map.SetUserWaypoint and UiMapPoint and UiMapPoint.CreateFromCoordinates then
		local ok = pcall(function()
			if C_Map.CanSetUserWaypointOnMap and not C_Map.CanSetUserWaypointOnMap(w.map) then error("no pins here") end
			C_Map.SetUserWaypoint(UiMapPoint.CreateFromCoordinates(w.map, x, y))
			if C_SuperTrack and C_SuperTrack.SetSuperTrackedUserWaypoint then C_SuperTrack.SetSuperTrackedUserWaypoint(true) end
		end)
		if ok then self.mapPin = { map = w.map, x = x, y = y }; how = "map pin" end
	end
	local mi = MapInfo(w.map)
	Print(("Waypoint: %s (%.1f, %.1f in %s)%s"):format(label, w.x, w.y, mi and mi.name or ("map " .. w.map),
		how and (" - " .. how) or ""))
end

------------------------------------------------------------------------
-- Refresh / sync
------------------------------------------------------------------------

-- The game writes SavedVariables at logout, but an instant logout (in an inn or city) can tear the
-- world down before PLAYER_LOGOUT, so the snapshot taken then comes back blank and is thrown away.
-- Keep a recent one in memory instead: refreshed on data events at most once a minute, out of combat,
-- and straight away on starting to rest or starting a logout countdown.
local AUTO_SNAPSHOT_GAP = 60

function WL:AutoSnapshot(force)
	if not self.char or (InCombatLockdown and InCombatLockdown()) then return end
	local now = time()
	if not force and now - (self.lastAutoSnapshot or 0) < AUTO_SNAPSHOT_GAP then return end
	self.lastAutoSnapshot = now
	pcall(self.Snapshot, self)
end

function WL:Refresh(now)
	if not self.char then return end
	if now then
		self.pending = false
		self:Evaluate()
		if self.Render then self:Render() end
		self:AutoSnapshot()
		return
	end
	if self.pending then return end
	self.pending = true
	C_Timer.After(0.4, function() if WL.pending then WL:Refresh(true) end end)
end

function WL:Sync(force)
	if InCombatLockdown() then Print("Can't sync in combat."); return end
	-- A reload mid-flight loses the game's land-early button, so wait until landed unless forced.
	if not force and UnitOnTaxi and UnitOnTaxi("player") then
		Print("You're on a flight: a reload now hides the land-early button. /wl sync! reloads anyway.")
		return
	end
	self:Snapshot()
	ReloadUI()
end

------------------------------------------------------------------------
-- Events
------------------------------------------------------------------------

local ev = CreateFrame("Frame")
WL.eventFrame = ev
local function Reg(e) pcall(ev.RegisterEvent, ev, e) end
for _, e in ipairs({ "ADDON_LOADED", "PLAYER_LOGIN", "PLAYER_LOGOUT", "QUEST_LOG_UPDATE", "QUEST_TURNED_IN",
	"QUEST_ACCEPTED", "PLAYER_LEVEL_UP", "BAG_UPDATE_DELAYED", "PLAYER_MONEY", "ZONE_CHANGED_NEW_AREA",
	"ZONE_CHANGED", "SKILL_LINES_CHANGED", "PLAYER_DEAD", "CHAT_MSG_LOOT", "BANKFRAME_OPENED",
	"BANKFRAME_CLOSED", "PLAYERBANKSLOTS_CHANGED", "PLAYERBANKBAGSLOTS_CHANGED", "TAXIMAP_OPENED", "TRADE_SKILL_SHOW", "TRADE_SKILL_UPDATE",
	"TRADE_SKILL_LIST_UPDATE", "GUILD_ROSTER_UPDATE", "MAIL_SHOW", "MAIL_INBOX_UPDATE", "MAIL_CLOSED",
	"MERCHANT_SHOW", "MERCHANT_UPDATE", "MERCHANT_CLOSED", "PLAYER_UPDATE_RESTING", "PLAYER_CAMPING",
	"TRAINER_SHOW", "TRAINER_UPDATE", "TRAINER_CLOSED", "CHAT_MSG_SKILL", "UNIT_SPELLCAST_SENT", "UNIT_SPELLCAST_SUCCEEDED",
	"AUCTION_HOUSE_SHOW", "AUCTION_HOUSE_CLOSED", "REPLICATE_ITEM_LIST_UPDATE", "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED",
	"AUCTION_HOUSE_BROWSE_RESULTS_ADDED", "COMMODITY_SEARCH_RESULTS_UPDATED", "ITEM_SEARCH_RESULTS_UPDATED",
	"AUCTION_ITEM_LIST_UPDATE", "QUEST_DETAIL", "QUEST_PROGRESS", "QUEST_COMPLETE", "QUEST_GREETING",
	"GOSSIP_SHOW", "PLAYER_ENTERING_WORLD", "ENCOUNTER_END" }) do Reg(e) end

ev:SetScript("OnEvent", function(_, event, a1, a2, a3, a4, a5)
	if event == "PLAYER_ENTERING_WORLD" then
		pcall(WL.CheckInstance, WL)
		return
	elseif event == "ENCOUNTER_END" then
		pcall(WL.EncounterEnd, WL, a1, a2, a3, a4, a5)
		return
	elseif event == "QUEST_DETAIL" or event == "QUEST_PROGRESS" or event == "QUEST_COMPLETE"
		or event == "QUEST_GREETING" or event == "GOSSIP_SHOW" then
		pcall(WL.SeeQuestNPC, WL)
		return
	elseif event == "UNIT_SPELLCAST_SENT" then
		if a1 == "player" then pcall(WL.GatherSent, WL, a1, a2, a3, a4) end
		return
	elseif event == "UNIT_SPELLCAST_SUCCEEDED" then
		if a1 == "player" and WL.gatherPending then pcall(WL.GatherDone, WL, a1, a2, a3) end
		return
	elseif event == "AUCTION_HOUSE_SHOW" then
		pcall(WL.AHOpened, WL)
		return
	elseif event == "AUCTION_HOUSE_CLOSED" then
		pcall(WL.AHClosed, WL)
		return
	elseif event == "REPLICATE_ITEM_LIST_UPDATE" or event == "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED"
		or event == "AUCTION_HOUSE_BROWSE_RESULTS_ADDED" or event == "COMMODITY_SEARCH_RESULTS_UPDATED"
		or event == "ITEM_SEARCH_RESULTS_UPDATED" or event == "AUCTION_ITEM_LIST_UPDATE" then
		pcall(WL.AHResults, WL, event, a1)
		return
	end
	if event == "ADDON_LOADED" then
		if a1 ~= "WowLink" then return end
		WowLinkDB = WowLinkDB or {}
		WowLinkDB.version = 1
		WowLinkDB.chars = WowLinkDB.chars or {}
		WowLinkDB.ui = WowLinkDB.ui or {}
		return
	end
	if event == "PLAYER_LOGIN" then
		-- Forever returns no realm name; fall back to the bare character name.
		local name = UnitName("player")
		local realm = GetNormalizedRealmName and GetNormalizedRealmName()
		if not realm or realm == "" then realm = ((GetRealmName and GetRealmName()) or ""):gsub("%s", "") end
		WL.key = (realm ~= "" and (name .. "-" .. realm)) or name
		for _, old in ipairs({ name .. "-", name }) do -- migrate keys from earlier versions
			if old ~= WL.key and WowLinkDB.chars[old] and not WowLinkDB.chars[WL.key] then
				WowLinkDB.chars[WL.key], WowLinkDB.chars[old] = WowLinkDB.chars[old], nil
			end
		end
		WowLinkDB.chars[WL.key] = WowLinkDB.chars[WL.key] or {}
		WL.char = WL.char or WowLinkDB.chars[WL.key]
		WL.char.notes = WL.char.notes or {}
		WL.char.journal = WL.char.journal or {}
		-- earlier versions: one pasted goal and one progress record
		local c = WL.char
		if IsGoal(c.imported) then
			c.pasted = c.pasted or {}
			c.pasted[c.imported.slot or WL.DEFAULT_SLOT] = c.imported
		end
		c.imported = nil
		if not c.goalStates then
			c.goalStates = {}
			if type(c.goalState) == "table" then c.goalStates[WL.DEFAULT_SLOT] = c.goalState end
		end
		WL.lastZone = GetZoneText()
		ReadQuestLog() -- fill title cache
		WL:SyncGoalState()
		WL:ApplyLogging()
		RequestGuildRoster()
		if WL.InitUI then WL:InitUI() end
		if not WL.goal then
			Print("No goal yet for " .. WL.key .. ". Type |cffffd100/wl copy|r to ask your AI for one.")
		end
		WL:Refresh(true)
		return
	end
	if not WL.char then return end
	if event == "PLAYER_LOGOUT" then
		local run = WL.char and WL.char.run
		if run and not run.left then run.last = time() end -- a reload continues the run; a next-day login doesn't
		pcall(WL.Snapshot, WL)
		return
	elseif event == "TAXIMAP_OPENED" then
		C_Timer.After(0.2, function() WL:SaveFlightPaths() end)
		return
	elseif event == "TRADE_SKILL_SHOW" or event == "TRADE_SKILL_UPDATE" or event == "TRADE_SKILL_LIST_UPDATE" then
		-- coalesce bursts of updates into one read
		if event == "TRADE_SKILL_SHOW" then WL.tradeShown = true end
		if not WL.recipeTimer then
			WL.recipeTimer = true
			C_Timer.After(0.5, function()
				WL.recipeTimer = nil
				WL:SaveRecipes()
				if WL.tradeShown then WL.tradeShown = nil; WL:CraftWindowOpened() end
			end)
		end
		return
	elseif event == "GUILD_ROSTER_UPDATE" then
		if not WL.guildTimer then -- fires often; read at most every 30s
			WL.guildTimer = true
			C_Timer.After(30, function() WL.guildTimer = nil end)
			pcall(WL.SaveGuild, WL)
		end
		return
	elseif event == "TRAINER_SHOW" or event == "TRAINER_UPDATE" or event == "TRAINER_CLOSED" then
		if event == "TRAINER_SHOW" then WL.trainerOpen = true end
		if event == "TRAINER_CLOSED" then WL.trainerOpen = false; return end
		if WL.trainerOpen and not WL.trainerTimer then -- filter clicks and purchases fire updates
			WL.trainerTimer = true
			C_Timer.After(0.5, function() WL.trainerTimer = nil; if WL.trainerOpen then pcall(WL.SaveTrainer, WL) end end)
		end
		return
	elseif event == "PLAYER_REGEN_DISABLED" then
		if WowLinkDB.autoMode ~= false then WL:SetSlot("quest", "combat") end
		return
	elseif event == "PLAYER_CAMPING" then
		WL:AutoSnapshot(true)
		return
	elseif event == "PLAYER_UPDATE_RESTING" then
		if IsResting and IsResting() then WL:AutoSnapshot(true) end
		if WowLinkDB.autoMode ~= false and IsResting and IsResting() and WL:ActiveSlot() ~= "craft" then
			WL:SetSlot("craft", "resting")
		end
		return
	elseif event == "MERCHANT_SHOW" or event == "MERCHANT_UPDATE" or event == "MERCHANT_CLOSED" then
		if event == "MERCHANT_SHOW" then WL.merchantOpen = true end
		if event == "MERCHANT_CLOSED" then WL.merchantOpen = false; return end
		if WL.merchantOpen and not WL.merchantTimer then -- item info can arrive a moment later
			WL.merchantTimer = true
			C_Timer.After(0.5, function() WL.merchantTimer = nil; if WL.merchantOpen then pcall(WL.SaveMerchant, WL) end end)
		end
		return
	elseif event == "MAIL_SHOW" or event == "MAIL_INBOX_UPDATE" or event == "MAIL_CLOSED" then
		if event == "MAIL_SHOW" then WL.mailOpen = true end
		if WL.mailOpen and not WL.mailTimer then -- inbox updates come in bursts
			WL.mailTimer = true
			C_Timer.After(0.5, function() WL.mailTimer = nil; if WL.mailOpen then pcall(WL.SaveMail, WL) end end)
		end
		if event == "MAIL_CLOSED" then pcall(WL.SaveMail, WL); WL.mailOpen = false end
		return
	elseif event == "BANKFRAME_OPENED" then
		WL.bankOpen = true
		C_Timer.After(0.3, function() WL:SaveBank() end) -- give the client a moment to fill the bank
		return
	elseif event == "BANKFRAME_CLOSED" then
		WL:SaveBank()
		WL.bankOpen = false
		return
	elseif event == "PLAYERBANKSLOTS_CHANGED" or event == "PLAYERBANKBAGSLOTS_CHANGED" then
		WL:SaveBank()
		return
	elseif event == "CHAT_MSG_LOOT" then
		pcall(WL.RecordLoot, WL, a1)
	elseif event == "CHAT_MSG_SKILL" then
		pcall(WL.RecordSkillUp, WL, a1)
		return
	elseif event == "PLAYER_LEVEL_UP" then
		WL:Log("Reached level " .. tostring(a1))
	elseif event == "QUEST_TURNED_IN" then
		WL:Log(("Turned in: %s (#%s)"):format(QuestTitle(a1), tostring(a1)))
		pcall(WL.RecordQuestNPC, WL, a1, "ender")
	elseif event == "QUEST_ACCEPTED" then
		local id = a2 or a1 -- classic: (logIndex, questID); modern: (questID)
		if id then
			WL:Log(("Accepted: %s (#%s)"):format(QuestTitle(id), tostring(id)))
			pcall(WL.RecordQuestNPC, WL, id, "giver")
		end
	elseif event == "PLAYER_DEAD" then
		WL:Log("Died in " .. (GetSubZoneText() ~= "" and (GetSubZoneText() .. ", ") or "") .. GetZoneText())
		local run = WL.char and WL.char.run
		if run and not run.left then run.deaths = (run.deaths or 0) + 1 end
	elseif event == "ZONE_CHANGED_NEW_AREA" then
		local z = GetZoneText()
		if z and z ~= "" and z ~= WL.lastZone then WL.lastZone = z; WL:Log("Entered " .. z) end
		pcall(WL.CheckInstance, WL)
	elseif event == "BAG_UPDATE_DELAYED" and WL.bankOpen then
		WL:SaveBank() -- items moved between bags and bank bags
	end
	WL:Refresh()
end)

------------------------------------------------------------------------
-- Item tooltips: your AI's verdict on items it has looked at (WowLink_Items in Inbox.lua)
------------------------------------------------------------------------

local function AddVerdict(tt, id)
	if not id then return end
	local pasted = WL.char and WL.char.verdicts
	local mine = WL:MyEntry(_G.WowLink_Items)
	local pv = type(pasted) == "table" and pasted[id] or nil
	local mv = type(mine) == "table" and mine[id] or nil
	local v = pv or mv
	if pv and mv then -- both sources rate this item: the more recently written one wins
		local mt = WL:MyEntry(_G.WowLink_ItemsUpdated)
		if (tonumber(mt) or 0) > (WL.char.verdictsUpdated or 0) then v = mv end
	end
	if type(v) ~= "string" then return end
	local low = v:lower()
	local r, g, b = 0.31, 0.76, 0.97
	if low:find("^upgrade") or low:find("^equip") then r, g, b = 0.25, 1, 0.25
	elseif low:find("^sell") then r, g, b = 1, 0.82, 0 -- Auction House: worth money
	elseif low:find("^vendor") or low:find("^skip") then r, g, b = 0.65, 0.65, 0.65 end
	tt:AddLine("Coach: " .. v, r, g, b, true)
	tt:Show()
end

------------------------------------------------------------------------
-- Recommended gear sets (WowLink_Loadouts in Inbox.lua): display only. The player equips by hand
-- and saves the game's own set; nothing here moves an item.
------------------------------------------------------------------------

local SLOT_INDEX = {}
for i, n in ipairs(SLOT_NAMES) do SLOT_INDEX[n] = i end
local SLOT_PAIR = { Finger1 = "Finger2", Finger2 = "Finger1", Trinket1 = "Trinket2", Trinket2 = "Trinket1" }

function WL:GearSets()
	local g = self:MyEntry(_G.WowLink_Loadouts)
	return type(g) == "table" and g or nil
end

local function SortedNames(t)
	local n = {}
	for k in pairs(t) do n[#n + 1] = k end
	table.sort(n)
	return n
end

-- A set entry is an item ID, or { id = ID, name = "Exact Name" } for random-suffix items
-- ("of Magic" vs. "of Power" share one ID; the name carries the suffix).
local function EntryID(v) if type(v) == "table" then return v.id, v.name end return v, nil end

local function WornMatches(slot, v)
	local i = SLOT_INDEX[slot]
	if not (i and GetInventoryItemID) then return false end
	local id, name = EntryID(v)
	if GetInventoryItemID("player", i) ~= id then return false end
	if not name then return true end
	local link = GetInventoryItemLink and GetInventoryItemLink("player", i)
	return link ~= nil and link:match("%[(.-)%]") == name
end

-- Worn count, and the missing slots with where each item is: bags, bank, or not on this character.
function WL:GearStatus(set)
	local ok, total, miss = 0, 0, {}
	for _, slot in ipairs(SLOT_NAMES) do
		local v = set[slot]
		if v then
			local id, wantName = EntryID(v)
			total = total + 1
			if WornMatches(slot, v) or (SLOT_PAIR[slot] and WornMatches(SLOT_PAIR[slot], v)) then
				ok = ok + 1
			else
				local where = "not on this character"
				local count = (C_Item and C_Item.GetItemCount) or GetItemCount
				if count then
					local inBags, all = count(id) or 0, count(id, true) or 0
					if inBags > 0 then where = "in bags" elseif all > 0 then where = "in the bank" end
				end
				local name = wantName or (C_Item and C_Item.GetItemInfo and C_Item.GetItemInfo(id)) or (GetItemInfo and GetItemInfo(id)) or ("item " .. id)
				miss[#miss + 1] = slot .. ": " .. name .. " (" .. where .. ")"
			end
		end
	end
	return ok, total, miss
end

function WL:PrintGear()
	local sets = self:GearSets()
	if not sets or not next(sets) then Print("No recommended gear sets yet: ask your AI for one."); return end
	for _, name in ipairs(SortedNames(sets)) do
		local ok, total, miss = self:GearStatus(sets[name])
		Print(("|cffffd100%s|r: %d/%d worn%s"):format(name, ok, total, ok == total and " - save it in the game's equipment manager" or ""))
		for _, m in ipairs(miss) do Print("   missing " .. m) end
	end
end

local function AddGearLine(tt, id)
	local sets = id and WL:GearSets()
	if not sets then return end
	local hits, shown = {}, nil
	for _, name in ipairs(SortedNames(sets)) do
		for slot, v in pairs(sets[name]) do
			local iid, want = EntryID(v)
			if iid == id and want and shown == nil then
				shown = (tt.GetItem and tt:GetItem()) or false -- the tooltip's item name, suffix included
			end
			if iid == id and (not want or not shown or shown == want) then hits[#hits + 1] = name .. " (" .. slot .. ")" end
		end
	end
	if #hits > 0 then
		tt:AddLine("Gear set: " .. table.concat(hits, ", "), 0.31, 0.76, 0.97, true)
		tt:Show()
	end
end

local function OnItemTooltip(tt, id)
	AddVerdict(tt, id)
	AddGearLine(tt, id)
end

if TooltipDataProcessor and TooltipDataProcessor.AddTooltipPostCall and Enum and Enum.TooltipDataType then
	TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Item, function(tt, data)
		if data and data.id then OnItemTooltip(tt, data.id) end
	end)
else
	local function hook(tt)
		local _, link = tt:GetItem()
		if link then OnItemTooltip(tt, tonumber(link:match("item:(%d+)"))) end
	end
	GameTooltip:HookScript("OnTooltipSetItem", hook)
	if ItemRefTooltip then ItemRefTooltip:HookScript("OnTooltipSetItem", hook) end
end

------------------------------------------------------------------------
-- Slash commands
------------------------------------------------------------------------

local HELP = {
	"|cffffd100/wl copy|r - copy your progress to paste into ChatGPT, Claude or any AI chat",
	"|cffffd100/wl paste|r - paste the AI's reply to load its goal",
	"|cffffd100/wl sync [note]|r - for AI agents using tools/wl.py: save progress and load new guidance (reloads UI), with an optional note; /wl sync! also reloads on a flight",
	"|cffffd100/wl note <text>|r - leave a note for your AI (|cffffd100/wl note|r lists, |cffffd100/wl note clear|r wipes)",
	"|cffffd100/wl mode [name]|r - switch between your goals (e.g. quest / craft); also the [mode] link on the tracker",
	"|cffffd100/wl automode|r - toggle auto switching: combat shows the quest goal; resting (inn or city) or a crafting profession window the craft goal",
	"|cffffd100/wl way|r - set the waypoint for the current step",
	"|cffffd100/wl gear|r - your AI's recommended gear sets: what's worn, and where the rest is",
	"|cffffd100/wl autoway|r - toggle setting waypoints automatically",
	"|cffffd100/wl tomtom|r - use TomTom's arrow when installed (on by default) or the game's map pin",
	"|cffffd100/wl chatlog|r, |cffffd100/wl combatlog|r - toggle the game's own chat / combat logging to disk",
	"|cffffd100/wl show|r, |cffffd100hide|r, |cffffd100lock|r, |cffffd100unlock|r, |cffffd100reset|r - tracker panel",
	"Click a step to tick or untick it; right-click it for its waypoint.",
}

SLASH_WOWLINK1, SLASH_WOWLINK2 = "/wl", "/wowlink"
SlashCmdList.WOWLINK = function(msg)
	local cmd, rest = (msg or ""):match("^%s*(%S*)%s*(.-)%s*$")
	cmd = cmd:lower()
	local ui = WowLinkDB.ui
	if cmd == "sync" or cmd == "sync!" then
		if rest ~= "" then WL:AddNote(rest) end
		WL:Sync(cmd == "sync!")
	elseif cmd == "copy" or cmd == "export" then
		WL:OpenExport()
	elseif cmd == "paste" or cmd == "import" then
		WL:OpenImport()
	elseif cmd == "note" then
		if rest == "" then
			if #WL.char.notes == 0 then Print("No notes.") end
			for i, n in ipairs(WL.char.notes) do Print(i .. ". " .. n.text) end
		elseif rest:lower() == "clear" then
			wipe(WL.char.notes); Print("Notes cleared.")
		else
			WL:AddNote(rest)
		end
	elseif cmd == "mode" then
		if rest == "" then WL:CycleSlot() else WL:SetSlot(rest:lower()) end
	elseif cmd == "automode" then
		WowLinkDB.autoMode = (WowLinkDB.autoMode == false)
		WL:UpdateAutoWatch()
		Print("Auto mode " .. (WowLinkDB.autoMode and "on: combat shows your quest goal; resting (inn or city) or opening a crafting profession shows your craft goal" or "off") .. ".")
	elseif cmd == "gear" then
		WL:PrintGear()
	elseif cmd == "way" then
		if WL.goal and WL.current then WL:SetWaypoint(WL.goal.steps[WL.current]) else Print("No current step.") end
	elseif cmd == "chatlog" or cmd == "combatlog" then
		WowLinkDB[cmd] = (WowLinkDB[cmd] == false)
		WL:ApplyLogging()
		Print((cmd == "chatlog" and "Chat" or "Combat") .. " logging to disk " .. (WowLinkDB[cmd] and "on" or "off") .. ".")
	elseif cmd == "tomtom" then
		WowLinkDB.tomtom = (WowLinkDB.tomtom == false)
		if not (TomTom and TomTom.AddWaypoint) then
			Print("TomTom isn't loaded. Install it to get a GPS-style arrow; WowLink uses the game's map pin meanwhile.")
		else
			Print("TomTom arrow " .. (WowLinkDB.tomtom and "on" or "off (using the game's map pin)") .. ".")
			WL.lastWaypoint = nil; WL:ClearWaypoint(); WL:Refresh(true)
		end
	elseif cmd == "autoway" then
		WowLinkDB.autoWaypoint = (WowLinkDB.autoWaypoint == false)
		Print("Auto waypoints " .. (WowLinkDB.autoWaypoint and "on" or "off") .. ".")
	elseif cmd == "show" or cmd == "hide" then
		ui.hidden = (cmd == "hide"); WL:Refresh(true)
	elseif cmd == "lock" or cmd == "unlock" then
		ui.locked = (cmd == "lock"); Print("Tracker " .. cmd .. "ed.")
	elseif cmd == "reset" then
		ui.pos = nil; ui.hidden = false; ui.collapsed = false
		if WL.PlaceFrame then WL:PlaceFrame() end
		WL:Refresh(true)
	elseif cmd == "" then
		ui.hidden = not ui.hidden; WL:Refresh(true)
	else
		for _, l in ipairs(HELP) do Print(l) end
	end
end
