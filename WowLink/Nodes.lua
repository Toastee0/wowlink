-- Known gathering spots on the maps: every ore (and optionally herb) spot WowLink has recorded,
-- shown on the world map and minimap whether or not a node is up right now. A round ore picture
-- marks them, so they look different from the game's own tracking blips. Display only.
-- The pins are drawn by the HereBeDragons library, which TomTom and many other addons include.
local WL = WowLink

local REF = "WowLink"
local MERGE = 1 -- map units (0-100): closer spots share one pin
local FALLBACK = { mining = "Interface\\Icons\\INV_Pick_02", herb = "Interface\\Icons\\INV_Misc_Flower_02" }
-- a word in the node's name -> the ore item whose icon to use (first match wins)
local ORES = { { "Truesilver", 7911 }, { "Dark Iron", 11370 }, { "Thorium", 10620 }, { "Mithril", 3858 },
	{ "Gold", 2776 }, { "Silver", 2775 }, { "Iron", 2772 }, { "Tin", 2771 }, { "Copper", 2770 } }

local worldIcons, miniIcons = {}, {}

local function Pins()
	if type(LibStub) ~= "table" and type(LibStub) ~= "function" then return nil end
	local ok, lib = pcall(LibStub, "HereBeDragons-Pins-2.0", true)
	return ok and lib or nil
end

local function IconFor(kind, name)
	if kind == "mining" then
		for _, o in ipairs(ORES) do
			if name:find(o[1], 1, true) then
				local get = (C_Item and C_Item.GetItemIconByID) or GetItemIcon
				local ok, tex = pcall(get, o[2])
				if ok and tex then return tex end
				break
			end
		end
	end
	return FALLBACK[kind] or FALLBACK.mining
end

-- One entry per place: spots of different ores that share a spawn point are merged,
-- with the most gathered one giving the icon.
function WL:NodePlaces()
	local byMap, places = {}, {}
	local db = WowLinkDB
	for _, rec in pairs(db.nodes or {}) do
		local show = (rec.kind == "herb" and db.nodePinsHerbs) or (rec.kind ~= "herb" and db.nodePins ~= false)
		if show and rec.map then
			byMap[rec.map] = byMap[rec.map] or {}
			for _, s in ipairs(rec.spots or {}) do
				table.insert(byMap[rec.map], { map = rec.map, x = s.x, y = s.y, n = s.n or 1, node = rec.node, kind = rec.kind })
			end
		end
	end
	for _, list in pairs(byMap) do
		table.sort(list, function(a, b)
			if a.n ~= b.n then return a.n > b.n end
			if a.node ~= b.node then return a.node < b.node end
			if a.x ~= b.x then return a.x < b.x end
			return a.y < b.y
		end)
		local merged = {}
		for _, s in ipairs(list) do
			local at
			for _, p in ipairs(merged) do
				if math.abs(p.x - s.x) < MERGE and math.abs(p.y - s.y) < MERGE then at = p; break end
			end
			if not at then
				at = { map = s.map, x = s.x, y = s.y, node = s.node, kind = s.kind, nodes = {}, counts = {} }
				merged[#merged + 1] = at
				places[#places + 1] = at
			end
			if not at.counts[s.node] then at.nodes[#at.nodes + 1] = s.node end
			at.counts[s.node] = (at.counts[s.node] or 0) + s.n
		end
	end
	return places
end

local function OnEnter(self)
	local p = self.place
	if not p then return end
	GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
	GameTooltip:SetText(p.kind == "herb" and "Known herb spot" or "Known mining spot")
	for _, name in ipairs(p.nodes) do
		GameTooltip:AddLine(("%s  |cff999999gathered %dx|r"):format(name, p.counts[name]), 1, 1, 1)
	end
	GameTooltip:Show()
end

local function Icon(pool, i, parent, size)
	local f = pool[i]
	if not f then
		f = CreateFrame("Frame", nil, parent)
		f:SetSize(size, size)
		f.tex = f:CreateTexture(nil, "ARTWORK")
		f.tex:SetAllPoints()
		f:SetAlpha(0.85)
		f:SetScript("OnEnter", OnEnter)
		f:SetScript("OnLeave", GameTooltip_Hide)
		f:EnableMouse(true)
		if f.SetMouseClickEnabled then pcall(f.SetMouseClickEnabled, f, false) end -- clicks go to the map
		pool[i] = f
	end
	return f
end

local function Dress(f, place)
	f.place = place
	f.tex:SetTexture(IconFor(place.kind, place.node))
	if not f.masked and f.tex.SetMask then -- round, unlike the square bag icon
		f.masked = true
		pcall(f.tex.SetMask, f.tex, "Interface\\CharacterFrame\\TempPortraitAlphaMask")
	end
end

-- Redraw every pin. Returns the number of places, or nil when the pin library isn't loaded.
function WL:ShowNodes()
	local pins = Pins()
	if not pins then return nil end
	pins:RemoveAllWorldMapIcons(REF)
	pins:RemoveAllMinimapIcons(REF)
	local places = self:NodePlaces()
	for i, p in ipairs(places) do
		local w, m = Icon(worldIcons, i, UIParent, 14), Icon(miniIcons, i, Minimap, 11)
		Dress(w, p); Dress(m, p)
		w:Hide(); m:Hide() -- the library shows them when they're in view
		pins:AddWorldMapIconMap(REF, w, p.map, p.x / 100, p.y / 100, HBD_PINS_WORLDMAP_SHOW_PARENT)
		pins:AddMinimapIconMap(REF, m, p.map, p.x / 100, p.y / 100, true, false)
	end
	return #places
end

-- /wl nodes [herbs]
function WL:NodesCommand(rest)
	local db = WowLinkDB
	local herbs = rest == "herbs" or rest == "herb"
	if herbs then db.nodePinsHerbs = not db.nodePinsHerbs
	else db.nodePins = (db.nodePins == false) end
	local on
	if herbs then on = db.nodePinsHerbs else on = db.nodePins end
	local n = self:ShowNodes()
	local what = herbs and "Known herb spots" or "Known mining spots"
	if not n then
		return what .. (on and " on" or " off") .. ", but map pins need an addon that includes HereBeDragons, such as TomTom."
	end
	return what .. " on the maps: " .. (on and "on" or "off") .. " (" .. n .. " pins in all)."
end
