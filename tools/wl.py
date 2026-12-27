"""WowLink bridge between your AI and the WowLink addon. Python 3.9+, standard library only.

  python tools/wl.py setup [PATH] [--copy]              find WoW, pick the game version, install the addon
  python tools/wl.py brief [CHAR]                       a paste-ready prompt + status for chat-only AIs
  python tools/wl.py prompt                             just the coaching prompt (same as PROMPT.md)
  python tools/wl.py status [CHAR] [--full] [--json]   what the character is up to
  python tools/wl.py changes [CHAR] [--since 3h|--prev] [--keep]   what changed: items, gear, money, skills, quests
                                                        (default: since you last asked; history in snapshots/)
  python tools/wl.py chars                              characters with snapshots
  python tools/wl.py done QUESTID... [--char CHAR]      has the character turned these in?
  python tools/wl.py goal CHAR FILE|- [--slot NAME] [--keep-id] [--clip]   set a goal (validates, writes Inbox.lua);
                                                        FILE may be a whole AI reply containing a ```json block.
                                                        --slot: which goal (default quest; e.g. craft); the player
                                                        switches between them in game. --clip: also copy it for /wl paste
  python tools/wl.py show CHAR [--slot NAME]            print a goal's JSON
  python tools/wl.py clear CHAR [--slot NAME]           remove a goal
  python tools/wl.py loot [CHAR] [--all]                recent drops with stats vs. equipped, plus live chat-log loot
  python tools/wl.py chat [N] [--grep REGEX]            tail the game's chat log (Logs/WoWChatLog.txt, live)
  python tools/wl.py combat [MINUTES] [CHAR]            kills, damage taken, deaths from the live combat log
  python tools/wl.py guild [CHAR] [--online] [--levels 25-35] [--grep TEXT]   guild roster: level, class, rank, last seen, notes
  python tools/wl.py vendors [TEXT] [--item TEXT]       vendors seen (any character): where, and what they sell at what price
  python tools/wl.py flips [--min 50s] [--recipes|--crafts|--arb]  vendor buys, crafts and AH-to-AH trades that make money
  python tools/wl.py ah [TEXT|ID]          AH prices by city (faction vs. neutral); no argument lists the AHs seen
  python tools/wl.py trainers [TEXT] [--all]            trainers seen: where, and what they teach at what cost and level
  python tools/wl.py mats [CHAR] RECIPE [N] ... [--buy]  materials for N crafts: own sub-recipes expanded, stock used, shortfall priced
  python tools/wl.py gear [CHAR] | gear CHAR NAME FILE|- [--clear]   recommended gear sets (2 per character), shown in game
  python tools/wl.py bags                              worn bags per character: size, free slots, who needs bigger ones
  python tools/wl.py find TEXT|ID [TEXT|ID...]           which characters hold an item: bags, bank, mailbox, worn
  python tools/wl.py nodes [TEXT] [--herb|--mining]      ore and herb spots gathered (when a gather cast succeeds), by zone
  python tools/wl.py quests [TEXT|ID...]                 quest givers and turn-ins seen (any character): NPC, map, coordinates
  python tools/wl.py runs [CHAR] [TEXT] [--all]         dungeon runs: when, how long, group, boss kills, wipes, deaths
  python tools/wl.py talents [CHAR]                 every talent: rank, row, tooltip text
  python tools/wl.py verdict CHAR ITEMID "text"|--clear  the AI's one-line verdict, shown in that item's tooltip
  python tools/wl.py render                             rebuild Inbox.lua from goals/ and verdicts/
  python tools/wl.py check                              syntax-check the addon's Lua (needs: pip install lupa)

The game writes SavedVariables only on /reload or logout, and reads Inbox.lua only
on /reload or login, so the player types /wl sync to exchange in both directions.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "WowLink"
GOALS = ROOT / "goals"
VERDICTS = ROOT / "verdicts"
LOADOUTS = ROOT / "loadouts"
GEAR_SLOTS = ["Head", "Neck", "Shoulder", "Shirt", "Chest", "Waist", "Legs", "Feet", "Wrist", "Hands", "Finger1", "Finger2",
              "Trinket1", "Trinket2", "Back", "MainHand", "OffHand", "Ranged", "Tabard"]
MAX_GEAR_SETS = 2
CONFIG = ROOT / "wowlink.json"
SNAPS = Path(os.environ.get("WOWLINK_SNAPSHOTS") or ROOT / "snapshots")  # per-character history of snapshots, for `changes`
SNAPS_KEEP = 200

sys.stdout.reconfigure(encoding="utf-8")

WOW_ROOTS = [r"C:\Program Files (x86)\World of Warcraft", r"C:\Program Files\World of Warcraft",
             r"C:\Games\World of Warcraft", r"D:\World of Warcraft", r"D:\Games\World of Warcraft",
             r"E:\World of Warcraft", "/Applications/World of Warcraft"]


def find_flavors(root):
    """Game-version folders (_retail_, _classic_era_, ...) under a WoW install."""
    root = Path(root)
    if (root / "WTF").is_dir() or (root / "Interface").is_dir():
        return [root]
    if not root.is_dir():
        return []
    return sorted(d for d in root.iterdir() if d.is_dir() and d.name.startswith("_") and d.name.endswith("_"))


def wow_dir():
    if os.environ.get("WOWLINK_WOW_DIR"):
        return Path(os.environ["WOWLINK_WOW_DIR"])
    if CONFIG.exists():
        return Path(json.loads(CONFIG.read_text(encoding="utf-8"))["wow_dir"])
    found = [f for r in WOW_ROOTS for f in find_flavors(r)]
    if len(found) == 1:
        return found[0]
    die("WoW folder not set up yet: run  python tools/wl.py setup"
        + (f"  (found {len(found)} game versions: {', '.join(str(f) for f in found)})" if found else ""))


class _LazyWow:
    """Path-like stand-in so WOW / "Logs" resolves the WoW folder only when first used."""
    def __truediv__(self, other):
        return wow_dir() / other

    def __str__(self):
        return str(wow_dir())


WOW = _LazyWow()


def inbox_path():
    """Inbox.lua inside the installed addon (a link back here, or a copy), else this repo's copy."""
    try:
        installed = WOW / "Interface" / "AddOns" / "WowLink"
        if (installed / "WowLink.toc").exists():
            return installed / "Inbox.lua"
    except SystemExit:
        pass
    return ADDON / "Inbox.lua"


def die(msg):
    print("error: " + msg, file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- Lua reading

class LuaReader:
    """Reads the subset of Lua that WoW writes to SavedVariables files."""

    NUM = re.compile(r"-?(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
    NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
    ESC = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v",
           "\\": "\\", '"': '"', "'": "'", "\n": "\n"}

    def __init__(self, text):
        self.s, self.i = text, 0

    def ws(self):
        s = self.s
        while self.i < len(s):
            if s[self.i] in " \t\r\n":
                self.i += 1
            elif s.startswith("--", self.i):
                if s.startswith("--[[", self.i):
                    j = s.find("]]", self.i)
                    self.i = len(s) if j < 0 else j + 2
                else:
                    j = s.find("\n", self.i)
                    self.i = len(s) if j < 0 else j + 1
            else:
                break

    def expect(self, ch):
        self.ws()
        if self.s[self.i] != ch:
            raise ValueError(f"expected {ch!r} at {self.i}")
        self.i += 1

    def string(self):
        q = self.s[self.i]
        self.i += 1
        out = []
        while True:
            c = self.s[self.i]
            if c == q:
                self.i += 1
                return "".join(out)
            if c == "\\":
                n = self.s[self.i + 1]
                if n.isdigit():
                    m = re.match(r"\d{1,3}", self.s[self.i + 1:])
                    out.append(chr(int(m.group())))
                    self.i += 1 + len(m.group())
                    continue
                out.append(self.ESC.get(n, n))
                self.i += 2
                continue
            out.append(c)
            self.i += 1

    def value(self):
        self.ws()
        c = self.s[self.i]
        if c == "{":
            return self.table()
        if c in "\"'":
            return self.string()
        m = self.NUM.match(self.s, self.i)
        if m:
            self.i = m.end()
            t = m.group()
            if "x" in t.lower():
                return int(t, 16)
            return float(t) if any(ch in t for ch in ".eE") else int(t)
        m = self.NAME.match(self.s, self.i)
        if m:
            self.i = m.end()
            return {"true": True, "false": False, "nil": None, "inf": float("inf"), "nan": None}.get(m.group(), m.group())
        if self.s.startswith("-inf", self.i):
            self.i += 4
            return float("-inf")
        raise ValueError(f"unexpected {c!r} at {self.i}")

    def table(self):
        self.i += 1
        d, n = {}, 0
        while True:
            self.ws()
            if self.s[self.i] == "}":
                self.i += 1
                break
            if self.s[self.i] == "[":
                self.i += 1
                k = self.value()
                self.expect("]")
                self.expect("=")
                d[k] = self.value()
            else:
                m = self.NAME.match(self.s, self.i)
                j = m and m.end()
                if m and re.match(r"\s*=(?!=)", self.s[j:]):
                    self.i = j
                    self.expect("=")
                    d[m.group()] = self.value()
                else:
                    n += 1
                    d[n] = self.value()
            self.ws()
            if self.s[self.i] in ",;":
                self.i += 1
        if d and all(isinstance(k, int) for k in d) and sorted(d) == list(range(1, len(d) + 1)):
            return [d[k] for k in range(1, len(d) + 1)]
        if not d:
            return []
        return {str(k): v for k, v in d.items()}

    def chunk(self):
        out = {}
        while True:
            self.ws()
            if self.i >= len(self.s):
                return out
            m = self.NAME.match(self.s, self.i)
            if not m:
                raise ValueError(f"expected name at {self.i}")
            self.i = m.end()
            self.expect("=")
            out[m.group()] = self.value()


# ---------------------------------------------------------------- Lua writing

LUA_KEYWORDS = set("and break do else elseif end false for function if in local nil not or repeat return then true until while".split())
ASCII_FIX = {"\u2014": "-", "\u2013": "-", "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
             "\u2026": "...", "\u00a0": " ", "\u2192": "->", "\u2022": "*"}


def ascii_fix(v):
    """Typographic punctuation -> plain ASCII (WoW's default fonts render it more reliably)."""
    if isinstance(v, str):
        for a, b in ASCII_FIX.items():
            v = v.replace(a, b)
        return v
    if isinstance(v, list):
        return [ascii_fix(x) for x in v]
    if isinstance(v, dict):
        return {k: ascii_fix(x) for k, x in v.items()}
    return v


def lua_str(s):
    s = ascii_fix(s)
    out = ['"']
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ord(ch) < 32:
            out.append("\\%03d" % ord(ch))
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def to_lua(v, ind=1):
    pad = "\t" * ind
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return "nil"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(round(v, 4))
    if isinstance(v, str):
        return lua_str(v)
    if isinstance(v, list):
        if not v:
            return "{}"
        return "{\n" + "".join(f"{pad}{to_lua(x, ind + 1)},\n" for x in v) + "\t" * (ind - 1) + "}"
    if isinstance(v, dict):
        if not v:
            return "{}"
        lines = []
        for k, x in v.items():
            key = k if re.fullmatch(r"[A-Za-z_]\w*", k) and k not in LUA_KEYWORDS else "[" + lua_str(k) + "]"
            lines.append(f"{pad}{key} = {to_lua(x, ind + 1)},\n")
        return "{\n" + "".join(lines) + "\t" * (ind - 1) + "}"
    raise TypeError(type(v))


# ---------------------------------------------------------------- game files

def account_dirs():
    base = WOW / "WTF" / "Account"
    if not base.is_dir():
        return []  # fresh install: nobody has logged in yet
    return [d for d in base.iterdir() if d.is_dir() and d.name != "SavedVariables"]


def saved_vars_path():
    accts = account_dirs()
    hits = [a / "SavedVariables" / "WowLink.lua" for a in accts if (a / "SavedVariables" / "WowLink.lua").exists()]
    if hits:
        return max(hits, key=lambda p: p.stat().st_mtime)
    return None


def load_db():
    p = saved_vars_path()
    if not p:
        return None, None
    data = LuaReader(p.read_text(encoding="utf-8", errors="replace")).chunk()
    db = data.get("WowLinkDB") or {}
    if isinstance(db.get("chars"), list):
        db["chars"] = {}
    # early addon versions keyed "Name-" when the client gave no realm
    db["chars"] = {k.rstrip("-"): v for k, v in (db.get("chars") or {}).items()}
    adopt_full_names(db)
    record_history(db)
    apply_faction_prices(db)
    return db, p


def first_name(key):
    """'Toastee' from 'Toastee', 'Toastee-Realm', 'Toastee Zero' or 'Toastee Zero-Realm'."""
    return re.split(r"[ -]", key, maxsplit=1)[0]


def adopt_full_names(db):
    """The addon now keys characters by full name where the game has surnames ("Toastee Zero"). Once a
    character's record has moved, move its goal, verdict, gear and history files too. Files stay put
    when several characters share the first name, since they could be anyone's."""
    chars = db.get("chars") or {}
    moved = False
    for key in chars:
        m = re.fullmatch(r"([^ -]+) [^-]+(-.*)?", key)
        if not m or [first_name(k) for k in chars].count(m[1]) > 1:
            continue
        for old in {m[1] + (m[2] or ""), m[1]}:
            pairs = [(p, GOALS / (key + p.name[len(old):])) for p in GOALS.glob("*.json")
                     if p.name == old + ".json" or p.name.startswith(old + ".")]
            pairs += [(d / (old + ext), d / (key + ext)) for d, ext in
                      ((VERDICTS, ".json"), (LOADOUTS, ".json"), (GOALS / "history", ""), (SNAPS, ""))]
            for src, dst in pairs:
                if src.exists() and not dst.exists():
                    try:
                        src.rename(dst)
                    except OSError as e:
                        print(f"warning: couldn't move {src.name} to {dst.name}: {e}", file=sys.stderr)
                        continue
                    moved = True
    if moved:
        render_inbox()


def apply_faction_prices(db):
    """Every recorded item price (bags, bank, mail, loot, vendor stock) becomes the faction AH's,
    where a per-city book has one: Auctionator's own price may come from a neutral (goblin) AH."""
    fb = faction_book(db)
    if not fb:
        return

    def walk(o):
        if isinstance(o, dict):
            i = o.get("id")
            if "ah" in o and isinstance(i, int) and i in fb:
                o["ah"], o["ahAge"] = fb[i][0], fb[i][1]
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk({k: v for k, v in db.items() if k not in ("prices", "ahPrices", "ahCities")})


def resolve_char(name, db, allow_new=False):
    chars = (db or {}).get("chars") or {}
    if not name:
        dated = [(c.get("snapshot", {}).get("t", 0), k) for k, c in chars.items() if isinstance(c, dict)]
        if not dated:
            die("no characters yet: log in with the addon enabled, then /wl sync")
        return max(dated)[1]
    low = name.lower()
    goals = goal_files()
    for keys in (chars, goals):  # characters the game knows come first; then ones with only a goal file
        exact = [k for k in keys if k.lower() == low]
        if exact:
            return exact[0]
        part = [k for k in keys if low in (k.lower().split("-")[0], first_name(k).lower())]
        if len(part) == 1:
            return part[0]
        if len(part) > 1:
            die(f"{name!r} is ambiguous, use the full name in quotes: {', '.join(sorted(part))}")
    if allow_new:
        return name
    die(f"unknown character {name!r}; known: {', '.join(sorted(set(chars) | set(goals))) or 'none'}")


# ---------------------------------------------------------------- formatting

def ago(t):
    if not t:
        return "never"
    d = time.time() - t
    if d < 90:
        return "just now"
    if d < 5400:
        return f"{round(d / 60)}m ago"
    if d < 172800:
        return f"{round(d / 3600)}h ago"
    return f"{round(d / 86400)}d ago"


def coins(c):
    c = int(c or 0)
    g, s, cp = c // 10000, (c // 100) % 100, c % 100
    return " ".join(x for x in [f"{g}g" if g else "", f"{s}s" if s else "", f"{cp}c"] if x)


DEFAULT_SLOT = "quest"


def goal_path(key, slot=DEFAULT_SLOT):
    return GOALS / (f"{key}.json" if slot == DEFAULT_SLOT else f"{key}.{slot}.json")


def load_goal(key, slot=DEFAULT_SLOT):
    p = goal_path(key, slot)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def goal_files():
    """{char key: {slot: goal}} from goals/*.json (Name.json = quest slot, Name.craft.json = craft slot)."""
    out = {}
    for p in sorted(GOALS.glob("*.json")):
        key, _, slot = p.stem.partition(".")
        out.setdefault(key, {})[slot or DEFAULT_SLOT] = json.loads(p.read_text(encoding="utf-8"))
    return out


def char_goals(key, c):
    """{slot: (goal, state)} as the addon sees them: goal file or pasted goal, whichever is newer."""
    goals = dict(goal_files().get(key) or {})
    pasted = dict(c.get("pasted") or {})
    imp = c.get("imported")  # earlier addon versions: one pasted goal
    if isinstance(imp, dict) and imp.get("steps"):
        pasted.setdefault(imp.get("slot") or DEFAULT_SLOT, imp)
    for slot, g in pasted.items():
        if isinstance(g, dict) and g.get("steps") and (slot not in goals or g.get("updated", 0) >= goals[slot].get("updated", 0)):
            goals[slot] = g
    states = c.get("goalStates") or {}
    if not states and c.get("goalState"):
        states = {DEFAULT_SLOT: c["goalState"]}
    return {slot: (g, states.get(slot) or {}) for slot, g in goals.items()}


def active_slot(c, goals):
    want = c.get("slot") or DEFAULT_SLOT
    if want in goals:
        return want
    order = sorted(goals, key=lambda k: ({"quest": 0, "craft": 1}.get(k, 9), k))
    return order[0] if order else want


def parse_slot(args):
    """Pull --slot NAME out of args; returns (slot, rest)."""
    slot, rest, i = DEFAULT_SLOT, [], 0
    while i < len(args):
        if args[i] == "--slot" and i + 1 < len(args):
            slot = args[i + 1].lower()
            i += 2
            continue
        rest.append(args[i])
        i += 1
    if not re.fullmatch(r"[a-z]{1,12}", slot):
        die("slot names are letters only, e.g. quest, craft")
    return slot, rest


# ---------------------------------------------------------------- snapshot history (for `changes`)

def mail_items(mail):
    """All attachments in the last mailbox read, as one item list."""
    return [x for m in (mail or {}).get("letters") or [] for x in m.get("items") or []]


def fmt_mail(c, w):
    mail = c.get("mail") or {}
    letters = mail.get("letters")
    if letters is None:
        w("\nMailbox: not seen yet (recorded when the player opens a mailbox).")
        return
    w(f"\n## Mailbox ({len(letters)} letters, as of {ago(mail.get('t'))})")
    for m in letters:
        bits = [f"from {m.get('from') or '?'}: {m.get('subject') or ''}".rstrip(": ")]
        if m.get("money"):
            bits.append(f"money {coins(m['money'])}")
        if m.get("cod"):
            bits.append(f"COD {coins(m['cod'])}")
        if m.get("items"):
            bits.append("; ".join(f"{x.get('name')} x{x.get('n') or 1} (#{x.get('id')}"
                                  f"{', AH ~' + coins(x['ah']) if x.get('ah') else ''})" for x in m["items"]))
        if m.get("days") is not None:
            bits.append(f"{m['days']:g}d left")
        w("- " + " | ".join(bits))


def inv_record(c):
    """The parts of a character worth diffing, in a compact form."""
    s = c.get("snapshot") or {}
    bank = c.get("bank") or {}
    mail = c.get("mail") or {}
    def items(lst):
        out = {}
        for b in lst or []:
            if b.get("id") is None:
                continue
            k = str(b["id"])
            out.setdefault(k, {"name": b.get("name"), "n": 0})["n"] += int(b.get("n") or 1)
        return out
    return {
        "t": s.get("t"), "level": s.get("level"), "xp": s.get("xp"), "xpMax": s.get("xpMax"),
        "money": s.get("money"), "zone": s.get("zone"),
        "bags": items(s.get("bags")),
        "bankT": bank.get("t"), "bank": items(bank.get("items")) if bank.get("items") is not None else None,
        "mailT": mail.get("t"), "mail": items(mail_items(mail)) if mail.get("letters") is not None else None,
        "equipment": {e.get("equipSlot"): {"id": e.get("id"), "name": e.get("name")}
                      for e in s.get("equipment") or [] if e.get("equipSlot")},
        "skills": {x.get("name"): x.get("rank") for x in s.get("skills") or [] if x.get("name")},
        "quests": {str(q.get("id")): q.get("title") for q in s.get("quests") or [] if q.get("id")},
        "completed": len(s.get("completedQuests") or []),
        "reps": {r["name"]: r for r in s.get("reps") or [] if r.get("name")},
    }


def record_history(db):
    """Store each new snapshot per character, so `changes` can diff any two of them. Never fails a command."""
    try:
        for key, c in ((db or {}).get("chars") or {}).items():
            if not isinstance(c, dict) or not (c.get("snapshot") or {}).get("t"):
                continue
            rec = inv_record(c)
            if not rec["equipment"] and not rec["bags"]:
                continue  # a blank logout snapshot: nothing to compare
            d = SNAPS / key
            p = d / f"{rec['t']}.json"
            if p.exists():
                continue
            d.mkdir(parents=True, exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="") as fh:
                json.dump(rec, fh)
            old = sorted(d.glob("[0-9]*.json"), key=lambda q: int(q.stem))
            for q in old[:-SNAPS_KEEP]:
                q.unlink()
    except OSError:
        pass


def stale_verdicts(key, c, names=None):
    """Verdicts that no longer fit, as (item id, gone?, line): the item is gone, or an Upgrade/Equip one
    is now worn, or a Sell/Vendor/Skip one is."""
    path = VERDICTS / f"{key}.json"
    mine = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    pasted = c.get("verdicts") if isinstance(c.get("verdicts"), dict) else {}
    allv = {str(k): v for k, v in pasted.items()}
    allv.update({str(k): v for k, v in mine.items()})
    if not allv:
        return []
    inv = inv_record(c)
    worn = {str(e.get("id")): e.get("name") for e in inv["equipment"].values() if e.get("id")}
    held = {}
    for part in ("bags", "bank", "mail"):
        for k, x in (inv.get(part) or {}).items():
            held.setdefault(k, x.get("name"))
    out = []
    for k, v in sorted(allv.items()):
        word = (str(v).split(":", 1)[0] or "").strip().lower()
        name = worn.get(k) or held.get(k) or (names or {}).get(int(k))
        label = f"{name} (#{k})" if name else f"#{k}"
        if k in worn and word in ("upgrade", "equip"):
            out.append((k, False, f"- {label} is equipped now; \"{v}\" is done: clear it or make it Keep:"))
        elif k in worn and word in ("sell", "vendor", "skip"):
            out.append((k, False, f"- {label} is equipped, but the verdict says \"{v}\""))
        elif k not in worn and k not in held:
            where = "bags, gear, bank or mail" if inv.get("bank") is not None else "bags, gear or mail (bank not seen)"
            pasted_only = k not in {str(x) for x in mine}
            out.append((k, inv.get("bank") is not None and not pasted_only, f"- {label}: not in {where}; \"{v}\""
                        + (" (pasted in game, so wl.py can't clear it; harmless while the item is gone)" if pasted_only else "")))
    return out


def stale_goal(goal, st, c):
    """Signs the goal no longer fits where the player is: levels gained and zones entered since it was written."""
    since = goal.get("updated") or 0
    if not since or st.get("completed"):
        return []
    j = [e for e in c.get("journal") or [] if (e.get("t") or 0) >= since]
    levels = [e for e in j if str(e.get("e", "")).startswith("Reached level")]
    zones = []
    for e in j:
        z = str(e.get("e", ""))
        if z.startswith("Entered ") and not z.startswith("Entered dungeon:") and z[8:] not in zones:
            zones.append(z[8:])
    out = []
    if len(levels) >= 2:
        out.append(f"{len(levels)} levels gained since it was written")
    if len(zones) >= 3:
        out.append("zones entered since: " + ", ".join(zones[-6:]))
    if time.time() - since > 3 * 86400:
        out.append(f"written {ago(since)}")
    return out


def counted(check):
    """(kind, how many) for a counted step, else (None, None)."""
    return next(((k, check[k]) for k in COUNTED if (check or {}).get(k)), (None, None))


def step_count(c, goal, i):
    """The count for step i (from 1) of a goal, as of the last sync. Same keys as CountKey in Core.lua."""
    step = goal["steps"][i - 1]
    key = f"wheel:{step['wheel']}" if step.get("wheel") else f"{goal.get('id')}:{i}"
    counts = c.get("counts")
    return int(((counts if isinstance(counts, dict) else {}).get(key) or {}).get("n") or 0)


def fmt_steps(goal, st, c=None):
    done = st.get("done") or {}
    if isinstance(done, list):
        done = {str(i + 1): v for i, v in enumerate(done)}
    lines, first = [], True
    for i, step in enumerate(goal["steps"], 1):
        d = done.get(str(i))
        if d:
            mark = f"[x] (auto {ago(d.get('t'))})" if d.get("how") == "auto" else f"[x] (ticked by player {ago(d.get('t'))})"
        elif d is False:
            mark = "[>] current (player unticked)" if first else "[ ] (player unticked)"
            first = False
        elif first:
            mark, first = "[>] current", False
        else:
            mark = "[ ]"
        kind, need = counted(step.get("check"))
        count = f" ({min(step_count(c or {}, goal, i), need)}/{need} {kind})" if need and not d else ""
        lines.append(f"  {i}. {mark} {step['text']}{count}")
    return lines


def bag_frames_line(frames):
    """'Backpack 16 (3 free), Small Silk Pack 10 (0 free)...' from a recorded bagFrames list, or None."""
    if not frames:
        return None
    parts = []
    for e in frames:
        name = e.get("name") or f"bag {e.get('bag')}"
        bit = f"{name} {e.get('slots')}"
        if e.get("free") is not None:
            bit += f" ({e['free']} free)"
        if e.get("family"):
            bit += " [special]"
        parts.append(bit)
    total = sum(e.get("slots") or 0 for e in frames)
    free = sum(e.get("free") or 0 for e in frames)
    return f"{total} slots, {free} free: " + "; ".join(parts)


def gear_report(key, c, sets, names=None):
    """Lines describing each recommended gear set against what the character wears and carries."""
    s = c.get("snapshot") or {}
    worn = {e.get("equipSlot"): e for e in s.get("equipment") or []}
    inv = inv_record(c)
    names = dict(names or {})
    for where in ("bags", "bank", "mail"):
        for k, e in (inv.get(where) or {}).items():
            names.setdefault(int(k), e.get("name"))
    for e in worn.values():
        if e.get("id"):
            names.setdefault(e["id"], e.get("name"))
    blz = {x.get("name"): x for x in s.get("equipSets") or []}
    out = []
    for name, items in sets.items():
        ok, miss = 0, []
        for slot, want in items.items():
            iid, wname = (want["id"], want["name"]) if isinstance(want, dict) else (want, None)
            def match(e):
                return (e or {}).get("id") == iid and (wname is None or (e or {}).get("name") == wname)
            pair = {"Finger1": "Finger2", "Finger2": "Finger1", "Trinket1": "Trinket2", "Trinket2": "Trinket1"}.get(slot)
            if match(worn.get(slot)) or (pair and match(worn.get(pair))):
                ok += 1
                continue
            where = [w for w in ("bags", "bank", "mail") if str(iid) in (inv.get(w) or {})]
            miss.append(f"{slot}: {wname or names.get(iid) or '#' + str(iid)} ({', '.join(where) or 'not on this character'})")
        line = f"Gear set {name}: {ok}/{len(items)} worn" + ("; missing " + "; ".join(miss) if miss else "")
        b = blz.get(name)
        if b and b.get("items") is not None:
            diff = [sl for sl, v in items.items() if b["items"].get(sl) != (v["id"] if isinstance(v, dict) else v)]
            line += (f". The game's '{name}' set differs in {', '.join(diff)}: re-save it once worn" if diff
                     else f". The game's '{name}' set matches")
        out.append(line)
    if s.get("equipSets"):
        other = [x.get("name") for x in s["equipSets"] if x.get("name") not in sets]
        if other:
            out.append("The game's equipment sets with no recommendation: " + ", ".join(other))
    return out


def cmd_gear(args):
    """gear [CHAR] | gear CHAR NAME FILE|- | gear CHAR NAME --clear: recommended gear sets (up to 2 per character),
    shown in game in item tooltips and by /wl gear. FILE is {"Back": 5542, "MainHand": {"id": 4570, "name": "Birchwood Maul of Magic"}, ...} with slot names
    as in status's Equipped list (Finger1/2 and Trinket1/2 accept either slot)."""
    db, _ = load_db()
    chars = (db or {}).get("chars") or {}
    if len(args) <= 1:
        key = resolve_char(args[0] if args else None, db)
        path = LOADOUTS / f"{key}.json"
        sets = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not sets:
            print(f"{key} has no recommended gear sets. Set one with: wl.py gear {key.split('-')[0]} NAME FILE|-")
        for line in gear_report(key, chars.get(key) or {}, sets, item_names(db)):
            print("- " + line)
        return
    key = resolve_char(args[0], db, allow_new=True)
    name = args[1]
    path = LOADOUTS / f"{key}.json"
    sets = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if len(args) > 2 and args[2] == "--clear":
        if sets.pop(name, None) is None:
            die(f"{key} has no gear set named {name!r}")
    else:
        if len(args) != 3:
            die("usage: wl.py gear CHAR NAME FILE|-   or   wl.py gear CHAR NAME --clear")
        if not re.fullmatch(r"[A-Za-z0-9 '_-]{1,24}", name):
            die("gear set name: 1-24 letters, digits, spaces, ' _ -")
        raw = sys.stdin.read() if args[2] == "-" else Path(args[2]).read_text(encoding="utf-8")
        items = extract_json(raw)
        if not isinstance(items, dict) or not items:
            die('gear set must be {"Slot": itemID, ...}')
        bad = [k for k in items if k not in GEAR_SLOTS]
        if bad:
            die(f"unknown slot(s) {', '.join(bad)}; use: {', '.join(GEAR_SLOTS)}")
        def norm(v):
            # A bare ID, or {"id": 4570, "name": "Birchwood Maul of Magic"} when a random suffix matters:
            # suffixed items share one ID, and the name tells them apart.
            if isinstance(v, dict):
                if not isinstance(v.get("name"), str) or not v["name"]:
                    raise ValueError
                return {"id": int(v["id"]), "name": v["name"]}
            return int(v)
        try:
            items = {k: norm(v) for k, v in items.items()}
        except (TypeError, ValueError, KeyError):
            die('each slot takes an item ID, or {"id": ID, "name": "Exact Item Name"} for random-suffix items')
        if name not in sets and len(sets) >= MAX_GEAR_SETS:
            die(f"{key} already has {MAX_GEAR_SETS} gear sets ({', '.join(sets)}): replace one by name or --clear it")
        sets[name] = {k: items[k] for k in GEAR_SLOTS if k in items}
    LOADOUTS.mkdir(exist_ok=True)
    if sets:
        path.write_text(json.dumps(sets, indent=1), encoding="utf-8")
    elif path.exists():
        path.unlink()
    render_inbox()
    for line in gear_report(key, chars.get(key) or {}, sets, item_names(db)):
        print("- " + line)
    print(f"{key}: {len(sets)} gear set(s). Player: /wl sync, then /wl gear in game.")


def cmd_status(args):
    full, as_json = "--full" in args, "--json" in args
    args = [a for a in args if not a.startswith("--")]
    db, path = load_db()
    if db is None:
        die("no WowLink SavedVariables yet: enable the addon, log in, then /wl sync")
    key = resolve_char(args[0] if args else None, db)
    c = db["chars"].get(key)
    if not isinstance(c, dict):
        die(f"no snapshot for {key} yet")
    if as_json:
        print(json.dumps(c, indent=1, ensure_ascii=False))
        return
    s = c.get("snapshot") or {}
    out = []
    w = out.append
    age = time.time() - s.get("t", 0)
    w(f"# {key}: level {s.get('level')} {s.get('race', '')} {s.get('class', '')}  (snapshot {ago(s.get('t'))})")
    if (c.get("snapshotSkipped") or 0) > (s.get("t") or 0):
        w(f"!! The save {ago(c['snapshotSkipped'])} came back blank (no gear, no XP: a sync during a loading screen or a"
          " bad logout), so this is the last good snapshot. Ask for another /wl sync once they're fully in the world.")
    elif age > 1800:
        w(f"!! Snapshot is {ago(s.get('t'))} old. If they're playing now, ask them to /wl sync first.")
    xp, xpmax = s.get("xp") or 0, s.get("xpMax") or 1
    w(f"XP {xp}/{xpmax} ({100 * xp // max(xpmax, 1)}%), rested {s.get('rested') or 0}  |  money {coins(s.get('money'))}  |  hearth {s.get('hearth')}")
    loc = s.get("zone", "?") + (f" > {s['subzone']}" if s.get("subzone") else "")
    if s.get("mapID"):
        loc += f"  [map {s['mapID']} {s.get('mapName', '')}" + (f", in {s['parentMap']}" if s.get("parentMap") else "") + "]"
    if s.get("x") is not None:
        loc += f" @ {s['x']}, {s['y']}"
    w("Location: " + loc + ("  (DEAD/GHOST)" if s.get("dead") else ""))
    if s.get("talentPoints"):
        w(f"Unspent talent points: {s['talentPoints']}")

    goals = char_goals(key, c)
    slot = active_slot(c, goals)
    goal, st = goals.get(slot, (None, {}))
    multi = len(goals) > 1
    w("")
    if goal:
        synced = st.get("id") == goal.get("id")
        w(f"## Current goal{f' [{slot}]' if multi else ''} #{goal['id']}: {goal['title']}  (written {ago(goal.get('updated'))}"
          + (f", in game since {ago(st.get('received'))})" if synced else ", NOT in game yet: player needs /wl sync)"))
        for line in fmt_steps(goal, st if synced else {}, c):
            w(line)
        if synced and st.get("completed"):
            w(f"  GOAL COMPLETE {ago(st['completed'])}")
        signs = stale_goal(goal, st if synced else {}, c)
        if signs:
            w("  !! Goal may be stale (" + "; ".join(signs) + "). Check it still fits, and rewrite it around where they are now.")
    else:
        w("## No current goal")
    for other in sorted(goals):
        if other == slot:
            continue
        og, ost = goals[other]
        osynced = ost.get("id") == og.get("id")
        odone = ost.get("done") if osynced else None
        ndone = sum(1 for v in (odone.values() if isinstance(odone, dict) else (odone or [])) if v)
        w(f"\n## Other goal [{other}] #{og['id']}: {og['title']}  ({ndone}/{len(og['steps'])} done"
          + ("" if osynced else ", not opened in game yet") + "; the player switches with the tracker's mode link)")
        if "--full" in args:
            for line in fmt_steps(og, ost if osynced else {}, c):
                w(line)

    notes = c.get("notes") or []
    if notes:
        since = max([0] + [g.get("updated", 0) for g, _ in goals.values()])
        w("\n## Notes from the player (/wl note)")
        for n in notes[-15:]:
            w(f"- {'NEW ' if n.get('t', 0) >= since else ''}{ago(n.get('t'))}: {n.get('text')}")

    j = c.get("journal") or []
    if j:
        w(f"\n## Journal (last {min(len(j), 25)} of {len(j)})")
        for e in j[-25:]:
            w(f"- {ago(e.get('t'))} [L{e.get('lvl')} {e.get('zone', '')}] {e.get('e')}")

    sv = stale_verdicts(key, c, item_names(db))
    if sv:
        gone = sum(1 for _, g, _ in sv if g)
        w(f"\n## Item verdicts to recheck ({len(sv)}: clear one with wl.py verdict {key} ID --clear"
          + (f"; wl.py verdict {key} --prune clears the {gone} for items no longer held" if gone else "") + ")")
        for _, _, line in sv[:8]:
            w(line)
        if len(sv) > 8:
            w(f"- ... and {len(sv) - 8} more")

    qs = s.get("quests") or []
    w(f"\n## Quest log ({len(qs)})")
    qdb = quest_db(db)
    for q in qs:
        flag = " COMPLETE" if q.get("complete") else (" FAILED" if q.get("failed") else "")
        w(f"- [{q.get('level')}] {q.get('title')} (#{q.get('id')}){flag}")
        for o in q.get("obj") or []:
            w(f"    {o}")
        ender = (qdb.get(q.get("id")) or {}).get("ender")
        if ender:
            w(f"    turn in: {quest_npc_where(ender)} (seen by {ender.get('by')})")

    sk = s.get("skills") or []
    prof, seen_prof = [], set()
    for x in sk:  # Forever reports some skill lines twice
        if x.get("cat") in ("Professions", "Secondary Skills") and x.get("name") not in seen_prof:
            seen_prof.add(x.get("name"))
            prof.append(x)
    if prof:
        w("\n## Professions: " + ", ".join(f"{x['name']} {x.get('rank')}/{x.get('max')}" for x in prof))
    if s.get("reps"):
        w("Reputation: " + ", ".join(fmt_rep(r) for r in s["reps"]))
    ups = c.get("skillUps") or {}
    listed = {x.get("name") for x in sk}
    ups = {k: v for k, v in ups.items() if k not in listed and isinstance(v, dict)}
    if ups:
        cap = f", cap {5 * s['level']}" if isinstance(s.get("level"), int) else ""
        w(f"Other skills (last skill-up message{cap}): " + ", ".join(
            f"{k} {v.get('rank')} ({ago(v.get('t'))})" for k, v in sorted(ups.items())))
    weap = [x for x in sk if "weapon" in str(x.get("cat") or "").lower() or x.get("name") == "Defense"]
    if weap:
        w("Weapon skills: " + ", ".join(f"{x['name']} {x.get('rank')}/{x.get('max')}" for x in weap
                                       if (x.get("rank") or 0) > 1))
    if full and s.get("skillAPI"):
        w("Skill API probe: " + ", ".join(s["skillAPI"]))
    if full and s.get("skillInfoKeys"):
        w("C_SkillInfo fields: " + s["skillInfoKeys"])
    if full and s.get("skillInfoRaw") and not weap:
        w("C_SkillInfo raw: " + s["skillInfoRaw"])
    for t in s.get("talents") or []:
        parts = ", ".join(f"{x.get('name')} {x.get('rank')}/{x.get('max')}" for x in t.get("list") or [])
        w(f"Talents, {t.get('name')} {t.get('spent')}" + (f": {parts}" if parts else ""))
        if full and t.get("open"):
            w("    not taken: " + ", ".join(f"{x.get('name')} (0/{x.get('max')}, row {x.get('row')})" for x in t["open"]))
    eq = s.get("equipment") or []
    if eq:
        w("\n## Equipped (ilvl)")
        w("; ".join(f"{e.get('equipSlot')}: {e.get('name')} ({e.get('ilvl')})" for e in eq))
    gpath = LOADOUTS / f"{key}.json"
    if gpath.exists():
        for line in gear_report(key, c, json.loads(gpath.read_text(encoding="utf-8"))):
            w(line)
    bl = bag_frames_line(s.get("bagFrames"))
    w("Bags: " + (bl or "not recorded yet (the addon records worn bags from this version on: /wl sync)"))
    if full and (c.get("bank") or {}).get("bagFrames"):
        w(f"Bank bags (as of {ago(c['bank'].get('t'))}): " + bag_frames_line(c["bank"]["bagFrames"]))
    loot = [x for x in (c.get("loot") or []) if x.get("slot")]
    if loot:
        w(f"\n## Recent gear drops (details: wl.py loot)")
        for x in loot[-8:]:
            w(f"- {ago(x.get('t'))}: {x.get('name')} ({QUALITY.get(x.get('q'), '?')}, {x.get('slot')}, ilvl {x.get('ilvl')}, req {x.get('req')}) #{x.get('id')}")
    flights = c.get("flight") or {}
    for cont, f in (flights.items() if isinstance(flights, dict) else []):
        w(f"\n## Flight paths on {cont} (as of {ago(f.get('t'))})")
        w("Known: " + ("; ".join(f.get("known") or []) or "none"))
        if f.get("unknown"):
            w("Not learned yet: " + "; ".join(f["unknown"]))
    if not flights:
        w("\nFlight paths: not seen yet (recorded when the player opens a flight master's map).")
    comp = s.get("completedQuests") or []
    w(f"\nCompleted quests: {len(comp)} (check specific ones with: wl.py done ID...)")
    if full:
        other = [x for x in sk if x not in prof]
        if other:
            w("\n## Other skills: " + ", ".join(f"{x['name']} {x.get('rank')}/{x.get('max')}" for x in other))
        bags = s.get("bags") or []
        w(f"\n## Bags ({len(bags)} kinds)")
        w("; ".join(f"{b.get('name')} x{b.get('n')} (#{b.get('id')}{', AH ~' + coins(b['ah']) if b.get('ah') else ''})" for b in bags))
        bank = c.get("bank") or {}
        if bank:
            items = bank.get("items") or []
            w(f"\n## Bank ({len(items)} kinds, as of {ago(bank.get('t'))})")
            w("; ".join(f"{b.get('name')} x{b.get('n')} (#{b.get('id')}{', AH ~' + coins(b['ah']) if b.get('ah') else ''})" for b in items))
        else:
            w("\nBank: not seen yet (recorded when the player opens their bank).")
        fmt_mail(c, w)
        recipes = c.get("recipes") or {}
        for prof, r in (recipes.items() if isinstance(recipes, dict) else []):
            lst = r.get("list") or []
            order = {"orange": 0, "yellow": 1, "green": 2, "gray": 3}
            lst = sorted(lst, key=lambda x: (order.get(x.get("diff"), 9), x.get("name") or ""))
            w(f"\n## {prof} recipes ({len(lst)} known, skill {r.get('rank')}/{r.get('max')}, as of {ago(r.get('t'))})")
            for x in lst:
                if x.get("diff") == "gray":
                    continue
                mats = ", ".join(f"{m.get('count')}x {m.get('name') or '#' + str(m.get('id'))} ({m.get('have', '?')})"
                                 for m in x.get("reagents") or [])
                can = f", can make {x['n']}" if x.get("n") else ""
                w(f"- [{x.get('diff')}] {x.get('name')}{can}: {mats}")
            gray = [x.get("name") for x in lst if x.get("diff") == "gray"]
            if gray:
                w(f"Gray (no skill-ups): {len(gray)} recipes")
    print("\n".join(out))


def cmd_chars(args):
    db, path = load_db()
    if not db:
        die("no WowLink SavedVariables yet")
    print(f"(from {path})")
    for k, c in sorted((db.get("chars") or {}).items()):
        s = c.get("snapshot") or {}
        gs = char_goals(k, c)
        desc = "; ".join(f"[{sl}] #{g['id']}: {g['title']}" for sl, (g, _) in sorted(gs.items()))
        print(f"{k}: level {s.get('level')} {s.get('class')} in {s.get('zone')}, snapshot {ago(s.get('t'))}"
              + (f", goals {desc}" if gs else ", no goal"))


def cmd_done(args):
    char = None
    if "--char" in args:
        i = args.index("--char")
        char = args[i + 1]
        args = args[:i] + args[i + 2:]
    db, _ = load_db()
    key = resolve_char(char, db)
    s = (db["chars"].get(key) or {}).get("snapshot") or {}
    comp = set(s.get("completedQuests") or [])
    inlog = {q.get("id"): q.get("title") for q in s.get("quests") or []}
    qdb = quest_db(db)
    for a in args:
        qid = int(a)
        state = "turned in" if qid in comp else (f"in quest log ({inlog[qid]})" if qid in inlog else "not done, not in log")
        print(f"{qid}: {state}")
        for role, label in (("giver", "from"), ("ender", "turn in")):
            r = (qdb.get(qid) or {}).get(role)
            if r:
                print(f"    {label}: {quest_npc_where(r)}")


def quest_db(db):
    """Quest givers and turn-ins recorded by the addon, keyed by int quest ID."""
    q = (db or {}).get("quests") or {}
    if isinstance(q, list):
        q = dict(enumerate(q, 1))
    return {int(k): v for k, v in q.items() if isinstance(v, dict)}


def quest_npc_where(r):
    who = r.get("npc") or "(no NPC: an item, a shared quest or an area)"
    if r.get("object"):
        who += " (object)"
    nid = f" npc {r['npcId']}" if r.get("npcId") and not r.get("object") else ""
    sub = f" > {r['sub']}" if r.get("sub") and r.get("sub") != r.get("zone") else ""
    m = f" [map {r['map']}]" if r.get("map") else ""
    pos = f" @ {r['x']}, {r['y']}" if r.get("x") is not None else ""
    return f"{who}{nid}, {r.get('zone') or '?'}{sub}{m}{pos}"


def fmt_run(r, open_=False):
    end = r.get("left") or (None if open_ else r.get("last"))
    dur = f", {int((end - r['t']) // 60)} min" if end and r.get("t") and end >= r["t"] else ""
    diff = f" ({r['difficulty']})" if r.get("difficulty") and r.get("difficulty") not in ("Normal", "") else ""
    head = f"- {r.get('name')}{diff}: {ago(r.get('t'))}, level {r.get('level')}{dur}" + (" (IN PROGRESS)" if open_ and not r.get("left") else "")
    bosses = r.get("bosses") or []
    kills = [b.get("name") for b in bosses if b.get("kill")]
    wipes = [b.get("name") for b in bosses if not b.get("kill")]
    bits = []
    bits.append(f"bosses killed: {', '.join(kills)}" if kills else "no boss kills recorded")
    if wipes:
        bits.append(f"wipes: {', '.join(wipes)}")
    bits.append(f"deaths {r.get('deaths') or 0}")
    group = r.get("group") or []
    who = ", ".join(f"{m.get('name')} ({m.get('level')} {str(m.get('class') or '').title()})".replace(" )", ")") for m in group)
    return [head, "    " + "; ".join(bits), "    group: " + (who or "solo")]


def cmd_runs(args):
    """runs [CHAR] [--all] [TEXT]: dungeon and raid runs: when, how long, group, boss kills, wipes and deaths."""
    show_all = "--all" in args
    args = [a for a in args if not a.startswith("--")]
    db, _ = load_db()
    chars = (db or {}).get("chars") or {}
    key, text = None, ""
    if args:
        low = args[0].lower()
        hit = [k for k in chars if low in (k.lower(), k.lower().split("-")[0], first_name(k).lower())]
        if len(hit) == 1:
            key, text = hit[0], " ".join(args[1:]).lower()
        else:
            text = " ".join(args).lower()
    keys = [key] if key else [k for k, c in chars.items() if isinstance(c, dict) and (c.get("runs") or c.get("run"))]
    if not keys:
        die("no dungeon runs recorded yet: enter a dungeon in game, then /wl sync")
    print("# Dungeon runs. Boss kills come from the game's encounter events; a boss the client sends none for"
          " won't show (wl.py combat has every kill for recent runs).")
    for k in keys:
        c = chars.get(k) or {}
        runs = list(c.get("runs") or [])
        if c.get("run"):
            runs.append(dict(c["run"], _open=True))
        runs = [r for r in runs if not text or text in str(r.get("name") or "").lower()]
        if not runs:
            continue
        names = {}
        for r in runs:
            names[r.get("name")] = names.get(r.get("name"), 0) + 1
        print(f"\n## {k}: {len(runs)} run(s) in {len(names)} instance(s): "
              + ", ".join(f"{n} x{x}" if x > 1 else str(n) for n, x in sorted(names.items(), key=lambda e: str(e[0]))))
        for r in (runs if show_all or text else runs[-10:])[::-1]:
            for line in fmt_run(r, r.get("_open")):
                print(line)
        if not (show_all or text) and len(runs) > 10:
            print(f"(last 10 shown; --all for all {len(runs)})")


def cmd_quests(args):
    """quests [TEXT|ID...]: where quests were picked up and handed in, on any character."""
    db, _ = load_db()
    qdb = quest_db(db)
    if not qdb:
        die("no quest givers recorded yet: accept or turn in a quest in game, then /wl sync")
    ids = {int(a) for a in args if a.isdigit()}
    text = " ".join(a for a in args if not a.isdigit()).lower()

    def hay(qid, q):
        parts = [str(qid), q.get("name") or ""]
        for role in ("giver", "ender"):
            r = q.get(role) or {}
            parts += [r.get("npc") or "", r.get("zone") or "", r.get("sub") or ""]
        return " ".join(parts).lower()

    shown = [(qid, q) for qid, q in qdb.items() if (not ids or qid in ids) and (not text or text in hay(qid, q))]
    if not shown:
        die("no recorded quest matches")
    shown.sort(key=lambda e: ((e[1].get("giver") or e[1].get("ender") or {}).get("zone") or "", e[1].get("name") or ""))
    print(f"# {len(shown)} of {len(qdb)} quest(s) with a giver or turn-in seen in game."
          " Coordinates are where the player stood at the NPC: safe for waypoints.")
    for qid, q in shown:
        print(f"- {q.get('name') or 'quest'} (#{qid})")
        for role, label in (("giver", "from"), ("ender", "turn in")):
            r = q.get(role)
            if r:
                print(f"    {label}: {quest_npc_where(r)}  ({ago(r.get('t'))}, {r.get('by')})")


# ---------------------------------------------------------------- loot and logs

QUALITY = {0: "poor", 1: "common", 2: "uncommon", 3: "rare", 4: "epic", 5: "legendary", 6: "artifact", 7: "heirloom"}
SLOT_MAP = {"HEAD": ["Head"], "NECK": ["Neck"], "SHOULDER": ["Shoulder"], "BODY": ["Shirt"], "CHEST": ["Chest"],
            "ROBE": ["Chest"], "WAIST": ["Waist"], "LEGS": ["Legs"], "FEET": ["Feet"], "WRIST": ["Wrist"],
            "HAND": ["Hands"], "FINGER": ["Finger1", "Finger2"], "TRINKET": ["Trinket1", "Trinket2"],
            "CLOAK": ["Back"], "WEAPON": ["MainHand", "OffHand"], "2HWEAPON": ["MainHand", "OffHand"],
            "WEAPONMAINHAND": ["MainHand"], "WEAPONOFFHAND": ["OffHand"], "SHIELD": ["OffHand"],
            "HOLDABLE": ["OffHand"], "RANGED": ["Ranged"], "RANGEDRIGHT": ["Ranged"], "THROWN": ["Ranged"],
            "RELIC": ["Ranged"], "TABARD": ["Tabard"]}


def fmt_stats(st):
    if not st:
        return "no stats"
    st = {k: v for k, v in st.items() if not re.fullmatch(r"RESISTANCE[1-6]_NAME", k)}
    return ", ".join(f"{k.replace('_', ' ').title()} {round(v, 1):g}" if isinstance(v, (int, float)) else f"{k} {v}"
                     for k, v in sorted(st.items()))


def fmt_fx(fx):
    """Equip / Use / Chance on hit lines from the item's tooltip (procs that GetItemStats leaves out)."""
    if isinstance(fx, dict):  # Lua arrays can arrive as {1: ..., 2: ...}
        fx = [fx[k] for k in sorted(fx)]
    if not fx:
        return ""
    return "; " + "; ".join(str(f) for f in fx)


def fmt_item(x):
    trade = ""
    b = x.get("bound")
    if b is True:
        trade = ", soulbound"
    elif b == "some":
        trade = ", some soulbound"
    elif b is False:
        trade = ", Bind on Equip, tradeable" if x.get("bind") == "BoE" else ", tradeable"
    if x.get("vendor") and b is not None:
        trade += f", vendor {coins(x['vendor'])}"
    if x.get("ah"):
        age = x.get("ahAge")
        trade += f", AH ~{coins(x['ah'])}" + ("" if age is None else (" seen today" if age == 0 else f" seen {age}d ago"))
    return (f"{x.get('name')} #{x.get('id')} [{QUALITY.get(x.get('q'), '?')} {x.get('sub') or x.get('type') or ''}"
            f" {x.get('slot') or ''}, ilvl {x.get('ilvl')}, req {x.get('req')}{trade}]: {fmt_stats(x.get('stats'))}"
            f"{fmt_fx(x.get('fx'))}")


def chat_log_path():
    p = WOW / "Logs" / "WoWChatLog.txt"
    return p if p.exists() else None


def tail_lines(path, max_bytes=2_000_000):
    with open(path, "rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - max_bytes))
        data = fh.read().decode("utf-8", errors="replace")
    lines = data.splitlines()
    return lines[1:] if size > max_bytes else lines


def chat_time(line):
    m = re.match(r"(\d+)/(\d+) (\d+):(\d+):(\d+)", line)
    if not m:
        return None
    mo, d, h, mi, s = map(int, m.groups())
    now = time.localtime()
    year = now.tm_year - (1 if (mo, d) > (now.tm_mon, now.tm_mday) else 0)
    return time.mktime((year, mo, d, h, mi, s, 0, 0, -1))


def cmd_loot(args):
    show_all = "--all" in args
    args = [a for a in args if not a.startswith("--")]
    db, _ = load_db()
    key = resolve_char(args[0] if args else None, db)
    c = db["chars"].get(key) or {}
    s = c.get("snapshot") or {}
    equipped = {e.get("equipSlot"): e for e in s.get("equipment") or []}
    print(f"# Loot for {key} (level {s.get('level')} {s.get('class')}), recorded by the addon up to {ago(s.get('t'))}")
    loot = c.get("loot") or []
    gear = loot if show_all else [x for x in loot if x.get("slot")]
    for x in gear[-25:]:
        print(f"\n- {ago(x.get('t'))} in {x.get('zone')}: {fmt_item(x)}" + (f" x{x['n']}" if (x.get('n') or 1) > 1 else ""))
        for slot in SLOT_MAP.get(x.get("slot") or "", []):
            e = equipped.get(slot)
            print(f"    vs {slot}: " + (fmt_item(e) if e else "(empty)"))
    bank = c.get("bank") or {}
    mail = c.get("mail") or {}
    for label, items in (("bags", s.get("bags")), (f"bank (as of {ago(bank.get('t'))})", bank.get("items")),
                         (f"mailbox (as of {ago(mail.get('t'))})", mail_items(mail))):
        gear = [b for b in items or [] if b.get("slot")]
        if gear:
            print(f"\n## Unequipped gear in {label}")
            for b in gear:
                print(f"- {fmt_item(b)}")
    p = chat_log_path()
    if p:
        since = s.get("t", 0)
        live = [l for l in tail_lines(p) if "You receive" in l or "You create" in l]
        live = [l for l in live if (chat_time(l) or 0) > since]
        if live:
            print(f"\n## Since that snapshot (live chat log, names only; /wl sync for stats)")
            for l in live[-30:]:
                print("- " + l)


def parse_span(s):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([mhd])", s or "")
    if not m:
        die(f"--since wants a span like 30m, 3h or 2d, not {s!r}")
    return float(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)]


def cmd_changes(args):
    """changes [CHAR] [--since 3h|--prev] [--keep]: what changed between two snapshots (default: since you last asked)."""
    since = None
    if "--since" in args:
        i = args.index("--since")
        since = parse_span(args[i + 1] if i + 1 < len(args) else "")
        args = args[:i] + args[i + 2:]
    prev, keep = "--prev" in args, "--keep" in args
    args = [a for a in args if not a.startswith("--")]
    db, _ = load_db()
    key = resolve_char(args[0] if args else None, db)
    c = db["chars"].get(key) or {}
    d = SNAPS / key
    recs = sorted(d.glob("[0-9]*.json"), key=lambda q: int(q.stem)) if d.exists() else []
    if not recs:
        die(f"no snapshot history for {key} yet: /wl sync, run any wl.py command, then sync again later")
    load = lambda q: json.loads(q.read_text(encoding="utf-8"))
    cur = load(recs[-1])
    older = [q for q in recs[:-1]]
    marker = d / "seen.json"
    base, repeat = None, False
    if since is not None:
        cut = time.time() - since
        cand = [q for q in older if int(q.stem) <= cut]
        base = cand[-1] if cand else (older[0] if older else None)
    elif not prev and marker.exists():
        seen = json.loads(marker.read_text(encoding="utf-8")).get("t")
        repeat = seen == cur["t"]
        cand = [q for q in older if int(q.stem) <= (seen or 0) and int(q.stem) != cur["t"]]
        base = cand[-1] if cand else None
    if base is None and not since and older:
        base = older[-1]
    if base is None:
        die(f"only one snapshot of {key} so far ({ago(cur['t'])}); /wl sync again after playing a bit")
    old = load(base)
    n_between = sum(1 for q in recs if int(base.stem) < int(q.stem) <= cur["t"])
    print(f"# Changes for {key}: snapshot {ago(old['t'])} -> {ago(cur['t'])} ({n_between} sync(s) apart)")
    if repeat:
        print("(no new sync since you last asked: this is the same comparison again; /wl sync for fresh data)")

    lines = []
    if old.get("level") != cur.get("level"):
        lines.append(f"Level {old.get('level')} -> {cur.get('level')}")
    elif cur.get("xpMax"):
        dx = (cur.get("xp") or 0) - (old.get("xp") or 0)
        if dx:
            lines.append(f"XP {dx:+,} ({cur.get('xp')}/{cur.get('xpMax')})")
    dm = (cur.get("money") or 0) - (old.get("money") or 0)
    if dm:
        lines.append(f"Money {'+' if dm > 0 else '-'}{coins(abs(dm))} (now {coins(cur.get('money'))})")
    if old.get("zone") != cur.get("zone"):
        lines.append(f"Zone {old.get('zone')} -> {cur.get('zone')}")
    for l in lines:
        print(l)

    # Items: net change across bags + bank, then what only moved between them.
    bank_seen = cur.get("bank") is not None and old.get("bank") is not None
    mail_seen = cur.get("mail") is not None and old.get("mail") is not None
    def total(r):
        t = {}
        for src in (r.get("bags") or {}, (r.get("bank") or {}) if bank_seen else {},
                    (r.get("mail") or {}) if mail_seen else {}):
            for k, v in src.items():
                t.setdefault(k, {"name": v["name"], "n": 0})["n"] += v["n"]
        return t
    a, b = total(old), total(cur)
    names = {k: (b.get(k) or a.get(k))["name"] for k in set(a) | set(b)}
    delta = {k: (b.get(k, {}).get("n", 0) - a.get(k, {}).get("n", 0)) for k in names}
    fmt = lambda ks: "; ".join(f"{names[k]} {delta[k]:+d} (#{k})" for k in sorted(ks, key=lambda k: names[k] or ""))
    gained = [k for k, v in delta.items() if v > 0]
    lost = [k for k, v in delta.items() if v < 0]
    scope = ("bags + bank" if bank_seen else "bags only (no bank record to compare)") + (" + mailbox" if mail_seen else "")
    print(f"\n## Items, {scope}")
    if old.get("bankT") == cur.get("bankT") and bank_seen:
        print(f"(bank last opened {ago(cur.get('bankT'))}: bank moves since then show up as bag changes)")
    print("Gained: " + (fmt(gained) or "nothing"))
    print("Gone (sold, used, mailed, destroyed): " + (fmt(lost) or "nothing"))
    if bank_seen and old.get("bankT") != cur.get("bankT"):
        ob, cb = old.get("bank") or {}, cur.get("bank") or {}
        moved = []
        for k in set(ob) | set(cb):
            dn = cb.get(k, {}).get("n", 0) - ob.get(k, {}).get("n", 0)
            if dn and delta.get(k, 0) != dn:
                moved.append(f"{names[k]} {dn:+d}")
        if moved:
            print("Bank (+ deposited, - withdrawn): " + "; ".join(sorted(moved)))
    if mail_seen and old.get("mailT") != cur.get("mailT"):
        om, cm = old.get("mail") or {}, cur.get("mail") or {}
        moved = []
        for k in set(om) | set(cm):
            dn = cm.get(k, {}).get("n", 0) - om.get(k, {}).get("n", 0)
            if dn and delta.get(k, 0) != dn:
                moved.append(f"{names[k]} {dn:+d}")
        if moved:
            print("Mailbox (+ arrived, - taken out): " + "; ".join(sorted(moved)))

    eo, ec = old.get("equipment") or {}, cur.get("equipment") or {}
    eq = [f"{s}: {(eo.get(s) or {}).get('name') or '(empty)'} -> {(ec.get(s) or {}).get('name') or '(empty)'}"
          for s in sorted(set(eo) | set(ec)) if (eo.get(s) or {}).get("id") != (ec.get(s) or {}).get("id")]
    if eq:
        print("\n## Equipment\n" + "\n".join("- " + x for x in eq))

    so, sc = old.get("skills") or {}, cur.get("skills") or {}
    sk = [f"{n} {so.get(n)} -> {sc.get(n)}" for n in sorted(sc) if so.get(n) != sc.get(n)]
    if sk:
        print("\n## Skills\n" + ", ".join(sk))

    ro, rc = old.get("reps") or {}, cur.get("reps") or {}
    rp = []
    for n in sorted(rc) if ro else []:  # nothing to compare with before the first recorded sync
        d = (rc[n].get("total") or 0) - ((ro.get(n) or {}).get("total") or 0)
        if n not in ro:
            rp.append(f"{fmt_rep(rc[n])} (new)")
        elif d:
            up = " NEW STANDING" if rc[n].get("standing") != ro[n].get("standing") else ""
            rp.append(f"{n} {d:+d} (now {fmt_rep(rc[n])[len(n) + 1:]}){up}")
    if rp:
        print("\n## Reputation\n" + "\n".join("- " + x for x in rp))

    qo, qc = old.get("quests") or {}, cur.get("quests") or {}
    done = set((c.get("snapshot") or {}).get("completedQuests") or [])
    new_q = [f"{qc[i]} (#{i})" for i in qc if i not in qo]
    left = [f"{qo[i]} (#{i})" + (" turned in" if int(i) in done else " abandoned or failed")
            for i in qo if i not in qc]
    if new_q or left:
        print("\n## Quests")
        if new_q:
            print("Accepted: " + "; ".join(new_q))
        if left:
            print("Left the log: " + "; ".join(left))

    p = chat_log_path()
    if p:
        live = [l for l in tail_lines(p) if "You receive" in l or "You create" in l]
        live = [l for l in live if (chat_time(l) or 0) > (cur.get("t") or 0)]
        if live:
            print(f"\n## After the newest snapshot (live chat log; /wl sync to fold these in)")
            for l in live[-30:]:
                print("- " + l)
    if not keep and since is None and not prev:
        marker.write_text(json.dumps({"t": cur["t"]}), encoding="utf-8")


def cmd_chat(args):
    n, pat = 60, None
    if "--grep" in args:
        i = args.index("--grep")
        pat = re.compile(args[i + 1], re.I)
        args = args[:i] + args[i + 2:]
    if args:
        n = int(args[0])
    p = chat_log_path()
    if not p:
        die("no Logs/WoWChatLog.txt yet: chat logging starts when the addon loads (or type /chatlog)")
    lines = tail_lines(p)
    if pat:
        lines = [l for l in lines if pat.search(l)]
    print(f"(from {p}, modified {ago(p.stat().st_mtime)})")
    print("\n".join(lines[-n:]))


DMG_EVENTS = ("SWING_DAMAGE", "RANGE_DAMAGE", "SPELL_DAMAGE", "SPELL_PERIODIC_DAMAGE", "ENVIRONMENTAL_DAMAGE")


def parse_combat_line(line):
    import csv
    m = re.match(r"(\d+)/(\d+)/(\d+) (\d+):(\d+):(\d+)(?:\.\d+)?(?:[+-]\d+)?\s+(.*)", line)
    if not m:
        return None
    mo, d, y, h, mi, s = map(int, m.groups()[:6])
    t = time.mktime((y, mo, d, h, mi, s, 0, 0, -1))
    try:
        fields = next(csv.reader([m.group(7)]))
    except Exception:
        return None
    return t, fields


def cmd_combat(args):
    minutes = int(args[0]) if args else 30
    db, _ = load_db()
    key = resolve_char(args[1] if len(args) > 1 else None, db)
    me = key.split("-")[0].replace(" ", "-")  # the log writes "Name-Surname-Realm"
    logs = sorted((WOW / "Logs").glob("WoWCombatLog*.txt"), key=lambda p: p.stat().st_mtime)
    if not logs:
        die("no combat log yet: combat logging starts when the addon loads (or type /combatlog)")
    p = logs[-1]
    cutoff = time.time() - minutes * 60
    is_me = lambda n: n == me or n.startswith(me + "-")
    kills, deaths, recent_hits = {}, [], []
    taken = 0
    for line in tail_lines(p, 20_000_000):
        r = parse_combat_line(line)
        if not r or r[0] < cutoff:
            continue
        t, f = r
        ev = f[0]
        if len(f) < 9:
            continue
        src, dst = f[2], f[6]
        if ev == "PARTY_KILL" and is_me(src):
            kills[dst] = kills.get(dst, 0) + 1
        elif ev in DMG_EVENTS and is_me(dst):
            spell = f[10] if ev.startswith(("SPELL", "RANGE")) and len(f) > 10 else ("melee" if ev == "SWING_DAMAGE" else f[9])
            base = 9 if ev == "SWING_DAMAGE" else (10 if ev == "ENVIRONMENTAL_DAMAGE" else 12)
            if len(f) > base + 17 and re.match(r"(Player|Creature|Pet|Vehicle|0000)", f[base] or ""):
                # advanced combat logging inserts unit info before the amount: 17 fields or, on newer clients, 19.
                # It ends x, y, map, facing, level, and x is the first one with decimals.
                x = next((i for i in range(base + 8, min(base + 17, len(f))) if "." in f[i]), base + 12)
                base = x + 5
            amt = f[base] if len(f) > base else "?"
            try:
                taken += int(amt)
            except ValueError:
                pass
            recent_hits.append((t, f"{src or 'environment'}: {spell} for {amt}"))
            recent_hits = recent_hits[-10:]
        elif ev == "UNIT_DIED" and is_me(dst):
            deaths.append((t, list(recent_hits[-6:])))
    print(f"# Combat, last {minutes} min, {key} (from {p.name}, modified {ago(p.stat().st_mtime)})")
    print(f"Killing blows: {sum(kills.values())}" + (": " + ", ".join(f"{k} x{v}" for k, v in sorted(kills.items(), key=lambda kv: -kv[1])) if kills else ""))
    print(f"Damage taken (approx): {taken}")
    for t, hits in deaths:
        print(f"\nDIED {ago(t)}; last hits:")
        for ht, h in hits:
            print(f"  -{int(t - ht)}s {h}")
    if not deaths:
        print("No deaths.")


def cmd_verdict(args):
    if len(args) < 2:
        die('usage: wl.py verdict CHAR ITEMID "text" | wl.py verdict CHAR ITEMID --clear')
    db, _ = load_db()
    key = resolve_char(args[0], db, allow_new=True)
    path = VERDICTS / f"{key}.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if args[1] == "--prune":
        c = (db or {}).get("chars", {}).get(key) or {}
        if (c.get("bank") or {}).get("items") is None:
            die("the bank hasn't been seen yet, so items there can't be ruled out: open the bank in game, /wl sync")
        gone = [k for k, g, _ in stale_verdicts(key, c, item_names(db)) if g and k in data]
        for k in gone:
            print(f"cleared #{k}: {data.pop(k)}")
        if gone:  # keep the file's time: in game the newest verdict source wins, and pruning isn't a new verdict
            st = path.stat()
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.utime(path, (st.st_atime, st.st_mtime))
            render_inbox()
        print(f"{key}: {len(gone)} verdict(s) for items no longer held cleared, {len(data)} left. /wl sync to update tooltips.")
        return
    item = str(int(args[1]))
    if len(args) > 2 and args[2] == "--clear":
        data.pop(item, None)
    elif len(args) > 2:
        text = " ".join(args[2:])
        if len(text) > 90:
            die("keep verdicts under 90 chars; they show in a tooltip")
        data[item] = ascii_fix(text)
    else:
        die("give the verdict text or --clear")
    VERDICTS.mkdir(exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    render_inbox()
    print(f"{key}: {len(data)} item verdict(s). /wl sync to see them in tooltips.")


# ---------------------------------------------------------------- goals

CHECK_TYPES = {"level": int, "quest": int, "questInLog": int, "item": int, "count": int, "money": int,
               "zone": (int, str), "skill": str, "rank": int, "flight": str,
               "rep": str, "standing": str, "kills": int, "quests": int, "bosses": int, "gathers": int,
               "boss": str, "node": str}
COUNTED = ("kills", "quests", "bosses", "gathers")  # counted from when the step loads; WL.COUNTED in Core.lua
STANDINGS = ["Hated", "Hostile", "Unfriendly", "Neutral", "Friendly", "Honored", "Revered", "Exalted"]


def fmt_rep(r):
    st = r.get("standing") or 0
    name = STANDINGS[st - 1] if 1 <= st <= 8 else "?"
    return f"{r.get('name')} {name}" + (f" {r.get('cur')}/{r.get('max')}" if r.get("max") else "")


def validate(g):
    errs = []

    def keys(obj, allowed, where):
        if not isinstance(obj, dict):
            errs.append(f"{where} must be an object")
            return False
        for k in obj:
            if k not in allowed:
                errs.append(f"{where}: unknown key {k!r} (allowed: {', '.join(allowed)})")
        return True

    if not keys(g, ["title", "summary", "steps", "tips"], "goal"):
        return errs
    if not isinstance(g.get("title"), str) or not g["title"].strip():
        errs.append("goal.title is required")
    elif len(g["title"]) > 48:
        errs.append("goal.title over 48 chars (it's a one-line tracker header)")
    if "summary" in g and not isinstance(g["summary"], str):
        errs.append("goal.summary must be a string")
    if "tips" in g and not (isinstance(g["tips"], list) and all(isinstance(t, str) for t in g["tips"])):
        errs.append("goal.tips must be a list of strings")
    steps = g.get("steps")
    if not isinstance(steps, list) or not steps:
        errs.append("goal.steps must be a non-empty list")
        return errs
    if len(steps) > 12:
        errs.append("more than 12 steps: split it into a smaller goal")
    for i, s in enumerate(steps, 1):
        w = f"steps[{i}]"
        if not keys(s, ["text", "detail", "check", "waypoint", "wheel"], w):
            continue
        if "wheel" in s and not isinstance(s["wheel"], str):
            errs.append(f"{w}.wheel must be a string (the spin's id, set by tools/bridge.py)")
        if not isinstance(s.get("text"), str) or not s["text"].strip():
            errs.append(f"{w}.text is required")
        if "detail" in s and not isinstance(s["detail"], str):
            errs.append(f"{w}.detail must be a string")
        if "check" in s and keys(s["check"], list(CHECK_TYPES), f"{w}.check"):
            if not s["check"]:
                errs.append(f"{w}.check is empty")
            for k, v in s["check"].items():
                t = CHECK_TYPES.get(k)
                if t and (not isinstance(v, t) or isinstance(v, bool)):
                    errs.append(f"{w}.check.{k} has the wrong type")
            if "count" in s["check"] and "item" not in s["check"]:
                errs.append(f"{w}.check.count needs item")
            if "rank" in s["check"] and "skill" not in s["check"]:
                errs.append(f"{w}.check.rank needs skill")
            counted = [k for k in COUNTED if k in s["check"]]
            if len(counted) > 1:
                errs.append(f"{w}.check: one of {', '.join(counted)} per step")
            for k in counted:
                if isinstance(s["check"][k], int) and s["check"][k] < 1:
                    errs.append(f"{w}.check.{k} must be 1 or more")
            for k, needs in (("boss", "bosses"), ("node", "gathers")):
                if k in s["check"] and needs not in s["check"]:
                    errs.append(f"{w}.check.{k} needs {needs}")
            if "standing" in s["check"]:
                if "rep" not in s["check"]:
                    errs.append(f"{w}.check.standing needs rep")
                if str(s["check"]["standing"]).capitalize() not in STANDINGS:
                    errs.append(f"{w}.check.standing must be one of {', '.join(STANDINGS)}")
        if "waypoint" in s and keys(s["waypoint"], ["map", "x", "y", "label"], f"{w}.waypoint"):
            wp = s["waypoint"]
            if not isinstance(wp.get("map"), int):
                errs.append(f"{w}.waypoint.map must be a uiMapID integer")
            for ax in ("x", "y"):
                v = wp.get(ax)
                if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 100:
                    errs.append(f"{w}.waypoint.{ax} must be 0-100 (map percent, like guide coords)")
    return errs


LOADERS = 10  # goals the player can load between two reloads; Core.lua looks for up to 20


def loader_dirs():
    """The goal loaders beside the installed addon: load-on-demand addons that carry a copy of Inbox.lua, so
    /wl read can read a new goal without a reload. Made by setup."""
    try:
        addons = WOW / "Interface" / "AddOns"
    except SystemExit:
        return []
    return [d for d in sorted(addons.glob("WowLink_Goal[0-9][0-9]")) if (d / f"{d.name}.toc").exists()]


def make_loaders():
    """Create any missing loaders and refresh their TOCs. Returns how many are new."""
    addons, new = WOW / "Interface" / "AddOns", 0
    interface = re.search(r"^## Interface:.*$", (ADDON / "WowLink.toc").read_text(encoding="utf-8"), re.M).group(0)
    for i in range(1, LOADERS + 1):
        d = addons / f"WowLink_Goal{i:02d}"
        new += not d.exists()
        d.mkdir(exist_ok=True)
        (d / f"{d.name}.toc").write_text(
            f"{interface}\n## Title: WowLink goal loader {i}\n"
            "## Notes: Lets /wl read show a new goal without a reload. Leave it enabled.\n"
            "## Author: Toastee0\n## Group: WowLink\n## Dependencies: WowLink\n## LoadOnDemand: 1\n\nInbox.lua\n",
            encoding="utf-8", newline="\n")
    return new


def render_inbox():
    entries = {key: {"slots": slots} for key, slots in goal_files().items()}
    items, stamps = {}, {}
    for p in sorted(VERDICTS.glob("*.json")):
        v = json.loads(p.read_text(encoding="utf-8"))
        items[p.stem] = v
        stamps[p.stem] = int(p.stat().st_mtime)  # newest verdict source wins in game
    items_lua = "{\n" + "".join(
        f"\t[{lua_str(k)}] = {{\n" + "".join(f"\t\t[{int(i)}] = {lua_str(t)},\n" for i, t in v.items()) + "\t},\n"
        for k, v in items.items()) + "}"
    gear = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(LOADOUTS.glob("*.json"))}
    gear_lua = "{\n" + "".join(
        f"\t[{lua_str(k)}] = {{\n" + "".join(
            f"\t\t[{lua_str(n)}] = {{ " + "".join(
                f"{s} = {int(i)}, " if not isinstance(i, dict) else f"{s} = {{ id = {int(i['id'])}, name = {lua_str(i['name'])} }}, "
                for s, i in items.items()) + "},\n"
            for n, items in sets.items()) + "\t},\n"
        for k, sets in gear.items() if sets) + "}"
    body = to_lua(entries) if entries else "{\n}"
    text = ("-- Generated by tools/wl.py from goals/*.json, verdicts/*.json and loadouts/*.json. Do not edit by hand.\n"
            f"WowLink_Inbox = {body}\n\nWowLink_Items = {items_lua}\n\n"
            f"WowLink_ItemsUpdated = {to_lua(stamps) if stamps else '{}'}\n\n"
            f"WowLink_Loadouts = {gear_lua}\n\nWowLink_Written = {time.time():.3f}\n")
    inbox = inbox_path()
    inbox.write_text(text, encoding="utf-8", newline="\n")
    lua_ok = check_lua_file(inbox)
    if lua_ok is False:
        die("generated Inbox.lua failed the Lua syntax check (bug in wl.py)")
    for d in loader_dirs():
        (d / "Inbox.lua").write_text(text, encoding="utf-8", newline="\n")
    return len(entries)


def extract_json(raw):
    """Accept bare JSON, or a whole chat reply with the goal in a ```json block."""
    raw = raw.strip().lstrip("﻿")
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", raw, re.S)
    candidates = blocks + [raw]
    dec = json.JSONDecoder()
    for c in candidates:
        c = c.strip()
        start = c.find("{")
        if start < 0:
            continue
        try:
            obj, _ = dec.raw_decode(c[start:])
            return obj
        except json.JSONDecodeError as e:
            err = e
    die("no goal JSON found" + (f" ({err})" if "err" in locals() else "") +
        ". Paste the AI's reply or just its ```json block.")


def next_goal_id(key, cdata):
    """An id higher than any this character has used, in its goal files or in game."""
    used = [(st or {}).get("id") or 0 for st in (cdata.get("goalStates") or {}).values()]
    used.append((cdata.get("goalState") or {}).get("id") or 0)
    used += [g.get("id") or 0 for g in (cdata.get("pasted") or {}).values() if isinstance(g, dict)] \
        if isinstance(cdata.get("pasted"), dict) else []
    used += [g.get("id") or 0 for g in (goal_files().get(key) or {}).values()]
    return max(used + [0]) + 1


def save_goal(key, slot, gid, g):
    goal = {"id": gid, "updated": int(time.time()), **g}
    GOALS.mkdir(exist_ok=True)
    goal_path(key, slot).write_text(json.dumps(goal, indent=2, ensure_ascii=False), encoding="utf-8")
    return goal


def cmd_goal(args):
    keep = "--keep-id" in args
    clip = "--clip" in args
    slot, args = parse_slot([a for a in args if a not in ("--keep-id", "--clip")])
    if len(args) != 2:
        die("usage: wl.py goal CHAR FILE.json|- [--slot NAME] [--keep-id] [--clip]")
    db, _ = load_db()
    key = resolve_char(args[0], db, allow_new=True)
    raw = sys.stdin.read() if args[1] == "-" else Path(args[1]).read_text(encoding="utf-8")
    g = extract_json(raw)
    verdicts = g.pop("verdicts", None) if isinstance(g, dict) else None
    errs = validate(g)
    if verdicts is not None and not (isinstance(verdicts, dict) and all(isinstance(v, str) and len(v) <= 90 for v in verdicts.values())
                                     and all(str(k).isdigit() for k in verdicts)):
        errs.append('verdicts must be {"itemID": "text up to 90 chars", ...}')
    if errs:
        die("goal rejected:\n  " + "\n  ".join(errs))
    g = ascii_fix(g)
    old = load_goal(key, slot)
    cdata = (((db or {}).get("chars") or {}).get(key) or {})
    if keep and old:
        gid = old["id"]
    else:
        gid = next_goal_id(key, cdata)
        if old:
            archive_goal(key, slot, old)
    goal = save_goal(key, slot, gid, g)
    if verdicts:
        path = VERDICTS / f"{key}.json"
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        data.update({str(int(k)): ascii_fix(v) for k, v in verdicts.items()})
        VERDICTS.mkdir(exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"{len(verdicts)} item verdict(s) saved.")
    render_inbox()
    print(f"Goal #{gid} for {key} [{slot}]: {goal['title']} ({len(goal['steps'])} steps)"
          + (" [revised in place, progress kept]" if keep and old else ""))
    if clip:
        paste = {k: goal[k] for k in ("title", "summary", "steps", "tips") if k in goal}
        paste["slot"] = slot
        if verdicts:
            paste["verdicts"] = verdicts
        if copy_to_clipboard(json.dumps(paste, ensure_ascii=True, separators=(",", ":"))):
            print("Copied to the clipboard. Player: /wl paste, Ctrl+V, Load goal (no reload needed;"
                  " manual ticks start fresh). Or /wl sync.")
            return
        print("(couldn't reach the clipboard)")
    print("Player: /wl read in game shows it without a reload (/wl sync also saves progress for you)." if loader_dirs()
          else "Player: type /wl sync in game (or /reload) to load it.")


def archive_goal(key, slot, old):
    hist = GOALS / "history" / key
    hist.mkdir(parents=True, exist_ok=True)
    name = f"{old['id']:04d}.json" if slot == DEFAULT_SLOT else f"{slot}-{old['id']:04d}.json"
    (hist / name).write_text(json.dumps(old, indent=2, ensure_ascii=False), encoding="utf-8")


def copy_to_clipboard(text):
    for cmd in (["clip"], ["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        try:
            data = ("\ufeff" + text).encode("utf-16-le") if cmd == ["clip"] else text.encode("utf-8")
            if subprocess.run(cmd, input=data, capture_output=True).returncode == 0:
                return True
        except OSError:
            continue
    return False


def cmd_show(args):
    slot, args = parse_slot(args)
    db, _ = load_db()
    key = resolve_char(args[0] if args else None, db)
    g = load_goal(key, slot)
    print(json.dumps(g, indent=2, ensure_ascii=False) if g else f"no {slot} goal for {key}")


def cmd_clear(args):
    slot, args = parse_slot(args)
    db, _ = load_db()
    key = resolve_char(args[0] if args else None, db)
    p = goal_path(key, slot)
    if p.exists():
        archive_goal(key, slot, json.loads(p.read_text(encoding="utf-8")))
        p.unlink()
    render_inbox()
    print(f"Cleared the {slot} goal for {key}.")


# ---------------------------------------------------------------- lua checks / install

def check_lua_file(path):
    """True/False for syntax ok, None if lupa is not installed."""
    try:
        import lupa.lua51 as lupa
    except ImportError:
        return None
    rt = lupa.LuaRuntime()
    ok, err = rt.eval("function(src, name) local f, e = loadstring(src, name); return f ~= nil, e end")(
        Path(path).read_text(encoding="utf-8"), "@" + Path(path).name)
    if not ok:
        print(f"  {err}", file=sys.stderr)
    return bool(ok)


def cmd_check(args):
    bad = 0
    for p in sorted(ADDON.glob("*.lua")):
        r = check_lua_file(p)
        if r is None:
            die("lupa not installed: python -m pip install --user lupa")
        print(f"{'ok  ' if r else 'FAIL'} {p.name}")
        bad += not r
    sys.exit(1 if bad else 0)


def cmd_setup(args):
    copy = "--copy" in args
    args = [a for a in args if not a.startswith("--")]
    roots = [args[0]] if args else WOW_ROOTS
    found = [f for r in roots for f in find_flavors(r)]
    if not found:
        die("couldn't find World of Warcraft. Pass its folder, e.g.\n"
            '  python tools/wl.py setup "D:\\Games\\World of Warcraft"')
    if len(found) == 1:
        flavor = found[0]
    else:
        print("Which game version do you play?")
        for i, f in enumerate(found, 1):
            print(f"  {i}. {f.name}   ({f})")
        if not sys.stdin.isatty():
            die("several found; rerun with the one you want, e.g.  python tools/wl.py setup \"" + str(found[0]) + '"')
        try:
            pick = input("Number: ").strip()
        except EOFError:
            die("several found; rerun with the one you want, e.g.  python tools/wl.py setup \"" + str(found[0]) + '"')
        if not pick.isdigit() or not 1 <= int(pick) <= len(found):
            die("no choice made")
        flavor = found[int(pick) - 1]
    CONFIG.write_text(json.dumps({"wow_dir": str(flavor)}, indent=2), encoding="utf-8")
    print(f"WoW folder: {flavor}  (saved in {CONFIG.name})")

    dst = flavor / "Interface" / "AddOns" / "WowLink"
    dst.parent.mkdir(parents=True, exist_ok=True)
    linked = False
    try:
        linked = dst.exists() and dst.resolve() == ADDON.resolve()
    except OSError:
        pass
    if linked:
        print("Addon already linked to this folder.")
    elif copy or (dst.exists() and not dst.is_symlink()):
        import shutil
        dst.mkdir(exist_ok=True)
        for f in ADDON.iterdir():
            if f.name == "Inbox.lua" and (dst / "Inbox.lua").exists():
                continue  # keep the player's current goals
            shutil.copy2(f, dst / f.name)
        print(f"Addon copied to {dst}. Rerun setup after updating WowLink to copy the new version.")
    else:
        if os.name == "nt":
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(ADDON)], capture_output=True, text=True)
            ok = r.returncode == 0
        else:
            try:
                os.symlink(ADDON, dst, target_is_directory=True)
                ok = True
            except OSError:
                ok = False
        if not ok:
            die(f"couldn't link {dst}; try:  python tools/wl.py setup --copy")
        print(f"Addon linked: {dst} -> {ADDON}")
    if make_loaders():
        print(f"Added {LOADERS} goal loaders (WowLink_Goal01 and up) for /wl read. Restart the game once so it sees them.")
    n = render_inbox()
    print(f"Inbox ready ({n} goal(s)). Start the game, enable WowLink in the AddOns list, log in, and type /wl sync.")


def coach_prompt():
    """The coaching prompt; WowLink/Chat.lua is the single source (the in-game /wl copy uses it too)."""
    src = (ADDON / "Chat.lua").read_text(encoding="utf-8")
    return re.search(r"local PROMPT = \[\[\n?(.*?)\]\]", src, re.S).group(1)


def cmd_brief(args):
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cmd_status(args)
        print()
        cmd_loot(args)
    print(coach_prompt())
    print("=== WOWLINK REPORT ===")
    print(buf.getvalue())


def cmd_talents(args):
    """talents [CHAR]: every talent in each tree with rank, row and tooltip text (when the client gives it)."""
    db, _ = load_db()
    key = resolve_char(args[0] if args else None, db)
    s = (db["chars"].get(key) or {}).get("snapshot") or {}
    tal = s.get("talents")
    if not tal:
        die("no talents recorded yet: /reload, then /wl sync")
    print(f"# Talents for {key} (level {s.get('level')} {s.get('class')}, as of {ago(s.get('t'))})")
    for t in tal:
        print(f"\n## {t.get('name')}: {t.get('spent')} points")
        rows = [(x, True) for x in t.get("list") or []] + [(x, False) for x in t.get("open") or []]
        rows.sort(key=lambda p: (p[0].get("row") or 0, p[0].get("name") or ""))
        for x, taken in rows:
            rank = f"{x.get('rank')}/{x.get('max')}" if taken else f"0/{x.get('max')}"
            desc = f": {x['desc']}" if x.get("desc") else ""
            print(f"- row {x.get('row')} {x.get('name')} {rank}{desc}")


def cmd_guild(args):
    """guild [CHAR] [--online] [--levels LO-HI] [--grep TEXT]: the guild roster as last seen by the addon."""
    online_only = "--online" in args
    lo, hi, grep = 0, 999, None
    rest = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--levels" and i + 1 < len(args):
            lo, _, hi = args[i + 1].partition("-")
            lo, hi = int(lo or 0), int(hi or lo or 999)
            i += 2
            continue
        if a == "--grep" and i + 1 < len(args):
            grep = args[i + 1].lower()
            i += 2
            continue
        if not a.startswith("--"):
            rest.append(a)
        i += 1
    db, _ = load_db()
    key = resolve_char(rest[0] if rest else None, db)
    g = (db["chars"].get(key) or {}).get("guild")
    if not g:
        die("no guild roster yet: the addon records it on login and /wl sync (after a /reload with this version)")
    ms = g.get("members") or []
    shown = [m for m in ms
             if (m.get("online") or not online_only) and lo <= (m.get("level") or 0) <= hi
             and (not grep or grep in " ".join(str(m.get(k) or "") for k in ("name", "class", "rank", "zone", "note")).lower())]
    shown.sort(key=lambda m: (not m.get("online"), -(m.get("level") or 0), m.get("name") or ""))
    n_on = sum(1 for m in ms if m.get("online"))
    print(f"# {g.get('name') or 'Guild'}: {len(ms)} members, {n_on} online (as of {ago(g.get('t'))}); showing {len(shown)}")
    for m in shown:
        seen = "online" if m.get("online") else (f"seen {m['lastDays']}d ago" if m.get("lastDays") is not None else "offline")
        where = f" in {m['zone']}" if m.get("online") and m.get("zone") else ""
        note = f"  [{m['note']}]" if m.get("note") else ""
        print(f"- {m.get('name')}: {m.get('level')} {m.get('class')}, {m.get('rank')}, {seen}{where}{note}")


def vendor_item_line(x):
    bits = [coins(x["price"]) if x.get("price") else "no gold price"]
    if x.get("stack"):
        bits[0] += f" for {x['stack']}"
    if x.get("altCost"):
        bits.append("plus tokens/items")
    if x.get("limited") is not None:
        bits.append(f"limited: {x['limited']} left")
    if x.get("unusable"):
        bits.append("red (can't use/learn yet)")
    if x.get("ah"):
        age = x.get("ahAge")
        bits.append(f"AH ~{coins(x['ah'])}" + ("" if age is None else (" seen today" if age == 0 else f" seen {age}d ago")))
    gear = ""
    if x.get("slot"):
        gear = (f" [{x.get('sub') or ''} {x['slot']}, ilvl {x.get('ilvl')}, req {x.get('req')}]: {fmt_stats(x.get('stats'))}"
                f"{fmt_fx(x.get('fx'))}")
    elif x.get("type") == "Recipe":
        gear = " [recipe]"
    iid = f" #{x['id']}" if x.get("id") else ""
    return f"{x.get('name')}{iid}: {', '.join(bits)}{gear}"


def vendor_where(v):
    sub = f" > {v['subzone']}" if v.get("subzone") and v.get("subzone") != v.get("zone") else ""
    pos = f" @ {v['x']}, {v['y']}" if v.get("x") is not None else ""
    m = f" [map {v['map']}]" if v.get("map") else ""
    return f"{v.get('npc')}, {v.get('zone')}{sub}{m}{pos}"


def cmd_nodes(args):
    """nodes [TEXT] [--herb|--mining]: ore and herb nodes the player has gathered, by zone and node type."""
    kind = None
    rest = []
    for a in args:
        if a in ("--herb", "--herbs"):
            kind = "herb"
        elif a in ("--mining", "--ore"):
            kind = "mining"
        else:
            rest.append(a)
    text = " ".join(rest).lower()
    db, _ = load_db()
    recs = list(((db or {}).get("nodes") or {}).values())
    if not recs:
        die("no nodes recorded yet: mine or pick herbs in game, then /wl sync")
    recs = [r for r in recs if (not kind or r.get("kind") == kind)
            and (not text or text in f"{r.get('node')} {r.get('zone')} {r.get('map')}".lower())]
    if not recs:
        die(f"no nodes match '{text}'")
    zones = {}
    for r in recs:
        zones.setdefault((r.get("zone") or "?", r.get("map")), []).append(r)
    total = sum(len(r.get("spots") or []) for r in recs)
    print(f"# {total} gathering spot(s) in {len(zones)} zone(s). Coordinates are map 0-100, safe for waypoints;"
          " nodes respawn at nearby spots, so a cluster marks a route, not a fixed node.")
    for (zone, m), rs in sorted(zones.items(), key=lambda z: z[0][0]):
        n = sum(len(r.get("spots") or []) for r in rs)
        print(f"\n## {zone} [map {m}]: {n} spot(s)")
        for r in sorted(rs, key=lambda r: -len(r.get("spots") or [])):
            spots = sorted(r.get("spots") or [], key=lambda s: (s.get("x"), s.get("y")))
            seen = sum(s.get("n") or 1 for s in spots)
            last = max((s.get("t") or 0) for s in spots) if spots else 0
            print(f"- {r.get('node')} ({r.get('kind')}): {len(spots)} spot(s), gathered {seen}x, last {ago(last)}")
            if text or len(zones) == 1:
                for s in spots:
                    sub = f" {s['sub']}" if s.get("sub") else ""
                    times = f" x{s['n']}" if (s.get("n") or 1) > 1 else ""
                    print(f"    {s.get('x')}, {s.get('y')}{sub}{times}")
    if not text and len(zones) > 1:
        print("\n(Name a zone or node, e.g. `nodes badlands` or `nodes mithril`, to list coordinates.)")


ROUTES_FILE = ROOT / "routes.json"
# Flight point names shorten some zones ("Grom'gol, Stranglethorn"); map them to the map's zone name.
FLIGHT_ZONE_ALIASES = {"stranglethorn": "Stranglethorn Vale", "tirisfal": "Tirisfal Glades", "arathi": "Arathi Highlands",
                       "hillsbrad": "Hillsbrad Foothills", "silverpine": "Silverpine Forest", "hinterlands": "The Hinterlands",
                       "barrens": "The Barrens", "stonetalon": "Stonetalon Mountains", "dustwallow": "Dustwallow Marsh",
                       "thousand needles": "Thousand Needles", "eastern plaguelands": "Eastern Plaguelands"}


def load_routes():
    return json.loads(ROUTES_FILE.read_text(encoding="utf-8")) if ROUTES_FILE.exists() else {}


def load_links():
    return load_routes().get("links") or []


def load_nodes():
    """Hand-entered places inside a zone (a zeppelin tower, a dock) that links can end at."""
    return load_routes().get("nodes") or []


def save_routes(**parts):
    ROUTES_FILE.write_text(json.dumps({**load_routes(), **parts}, indent=1, ensure_ascii=False), encoding="utf-8")


def save_links(links):
    save_routes(links=links)


# Guessed minutes for legs nobody has timed. Only for ranking routes; always shown as guesses.
GUESS_MIN = {"walk": 3.0, "ride": 6.0, "link": 6.0, "fly": 6.0}


def mins(secs):
    return f"{int(secs) // 60}:{int(secs) % 60:02d}"


def flight_minutes(db, key):
    """f(from, to) -> (minutes, how). Recorded times first, then the return flight's, then a guess
    scaled from recorded flights on that continent (paths wind, so never from distance alone)."""
    trips = [t for t in ((db or {}).get("trips") or {}).values() if t.get("kind") == "fly" and t.get("n")]
    timed = {(t["from"], t["to"]): t for t in trips}
    pos = {}
    for c in ((db or {}).get("chars") or {}).values():
        for f in (c.get("flight") or {}).values():
            pos.update(f.get("pos") or {})

    def dist(a, b):
        p, q = pos.get(a), pos.get(b)
        if not (p and q) or p.get("map") != q.get("map"):
            return None
        # flight maps are 3:2, so a percent across is 1.5 times a percent down
        return ((1.5 * (p["x"] - q["x"])) ** 2 + (p["y"] - q["y"]) ** 2) ** 0.5
    rates = {}
    for (a, b), t in timed.items():
        d = dist(a, b)
        if d:
            rates.setdefault(pos[a]["map"], []).append(t["total"] / t["n"] / 60 / d)

    def f(a, b):
        for k, how in (((a, b), "timed"), ((b, a), "timed the other way")):
            t = timed.get(k)
            if t:
                avg = t["total"] / t["n"]
                return avg / 60, f"{mins(avg)}, {how} {t['n']}x"
        d = dist(a, b)
        r = sorted(rates.get(pos[a]["map"], [])) if d else []
        if r:
            m = max(0.5, d * r[len(r) // 2])
            return m, f"not timed, rough guess ~{m:.0f} min"
        return GUESS_MIN["fly"], "not timed"
    return f


def route_graph(db, key):
    """Zone graph: {zone_lower: {"name": display, "edges": [(other_lower, kind, detail, minutes, guessed)]}}."""
    g = {}
    rides = {(t["from"].lower(), t["to"].lower()): t for t in ((db or {}).get("trips") or {}).values()
             if t.get("kind") == "ride" and t.get("n")}

    def ride_time(a, b, kind):
        t = rides.get((a.lower(), b.lower())) or rides.get((b.lower(), a.lower()))
        if not t:
            return GUESS_MIN[kind], "not timed", True
        avg = t["total"] / t["n"]
        wait = (t.get("wait") or 0) / t["waitN"] if t.get("waitN") else 0
        return (avg + wait) / 60, f"{mins(avg)}{f' + {mins(wait)} wait' if wait else ''}, timed {t['n']}x", False

    def node(name):
        k = name.lower()
        g.setdefault(k, {"name": name, "edges": []})
        return k

    def edge(a, b, kind, detail, cost, both=True, guess=True):
        ka, kb = node(a), node(b)
        g[ka]["edges"].append((kb, kind, detail, cost, guess))
        if both:
            g[kb]["edges"].append((ka, kind, detail, cost, guess))

    for r in ((db or {}).get("crossings") or {}).values():
        a, b = r.get("fromZone"), r.get("toZone")
        if not (a and b):
            continue
        spots = sorted(r.get("spots") or [], key=lambda s: (bool(s.get("ride")), -(s.get("n") or 1)))
        s = spots[0] if spots else {}
        if s.get("ride"):  # a boat clipping a zone's map is not a stop there; timed rides give the real ends
            continue
        more = f" (+{len(spots) - 1} other spot(s))" if len(spots) > 1 else ""
        n = sum(x.get("n") or 1 for x in spots)
        detail = (f"walked: {a} {s.get('fx')}, {s.get('fy')} -> {b} {s.get('tx')}, {s.get('ty')}"
                  f" [{a} map {r.get('from')} / {b} map {r.get('to')}], crossed {n}x{more}")
        edge(a, b, "walk", detail, GUESS_MIN["walk"])
    places = {}
    for p in load_nodes():
        places[p["name"].lower()] = p["zone"]
        g[node(p["name"])]["place"] = True
        edge(p["zone"], p["name"], "place", f"{p['name']}: {p['zone']} {p['x']}, {p['y']} [map {p['map']}]"
             + (f" ({p['note']})" if p.get("note") else ""), 0.0, guess=False)
    links = load_links()
    zone_of = lambda n: places.get(n.lower(), n)  # rides are recorded by zone
    linked = {frozenset((zone_of(l["a"]).lower(), zone_of(l["b"]).lower())) for l in links}
    for l in links:
        m, how, guess = ride_time(zone_of(l["a"]), zone_of(l["b"]), "link")
        edge(l["a"], l["b"], "link", f"{l.get('how') or 'link'}: {l['a']} <-> {l['b']}"
             + (f" ({l['note']})" if l.get("note") else "") + f" [{how}]", m, guess=guess)
    for (a, b), t in rides.items():
        if frozenset((a, b)) not in linked:
            m, how, _ = ride_time(a, b, "ride")
            edge(t["from"], t["to"], "ride", f"boat or zeppelin: {t['from']} <-> {t['to']} [{how}]", m, guess=False)
    fmin = flight_minutes(db, key)
    c = ((db or {}).get("chars") or {}).get(key) or {}
    for cont, f in (c.get("flight") or {}).items():
        known = [n for n in (f.get("known") or []) if ", " in n]
        for a in known:
            for b in known:
                za, zb = (FLIGHT_ZONE_ALIASES.get(z.lower(), z) for z in (a.rsplit(", ", 1)[1], b.rsplit(", ", 1)[1]))
                if za.lower() != zb.lower():
                    m, how = fmin(a, b)
                    edge(za, zb, "fly", f"fly: {a} -> {b} ({key.split('-')[0]} knows both) [{how}]", m, both=False,
                         guess="not timed" in how)
    exits = list(((db or {}).get("exits") or {}).values())
    names = sorted({v["name"] for v in g.values()} | {e.get("zone") for e in exits if e.get("zone")}
                   | {t for e in exits for t in (e.get("toward") or {})}, key=len, reverse=True)
    for e in exits:
        text = e.get("text") or ""
        z = e.get("zone")
        if not z:
            continue
        node(z)
        to = next((n for n in names if n.lower() != z.lower() and n.lower() in text.lower()), None)
        if to:
            edge(z, to, "exit", f"game route: {z} {e.get('x')}, {e.get('y')} [map {e.get('map')}] \"{text}\"", GUESS_MIN["walk"], both=False)
    return g, exits


def find_zone(g, text, soft=False):
    t = text.lower()
    if t in g:
        return t
    hits = [k for k in g if t in k]
    hits = [k for k in hits if not g[k].get("place")] or hits  # a zone before a place named after it
    if len(hits) == 1:
        return hits[0]
    if not hits:
        if soft:
            return None
        die(f"no zone matching '{text}' in the route graph. Known: {', '.join(sorted(v['name'] for v in g.values()))}")
    die(f"'{text}' matches several zones: {', '.join(g[k]['name'] for k in hits)}")


def cmd_routes(args):
    """routes [ZONE] [--to ZONE] [--char NAME] | routes link A B HOW [NOTE] | routes unlink A B
    | routes node NAME ZONE MAP X Y [NOTE] | routes unnode NAME: zone connections from walked crossings, the game's quest-route exits, known flights and
    hand-entered links (boats, zeppelins), and the shortest path between two zones."""
    if args and args[0] == "link":
        if len(args) < 4:
            die('usage: wl.py routes link "ZONE A" "ZONE B" "HOW (boat Ratchet - Booty Bay)" ["NOTE"]')
        links = [l for l in load_links() if {l["a"].lower(), l["b"].lower()} != {args[1].lower(), args[2].lower()}]
        links.append({"a": args[1], "b": args[2], "how": args[3], **({"note": args[4]} if len(args) > 4 else {})})
        save_links(links)
        print(f"Linked {args[1]} <-> {args[2]} ({args[3]}). {len(links)} hand-entered link(s) in routes.json.")
        return
    if args and args[0] == "node":
        try:
            name, zone, m, x, y = args[1], args[2], int(args[3]), float(args[4]), float(args[5])
        except (IndexError, ValueError):
            die('usage: wl.py routes node "NAME" "ZONE" MAPID X Y ["NOTE"]')
        if not (0 <= x <= 100 and 0 <= y <= 100):
            die("coordinates are 0-100, like guide coordinates")
        nodes = [p for p in load_nodes() if p["name"].lower() != name.lower()]
        nodes.append({"name": name, "zone": zone, "map": m, "x": x, "y": y, **({"note": args[6]} if len(args) > 6 else {})})
        save_routes(nodes=nodes)
        print(f"Node {name}: {zone} {x}, {y} [map {m}]. {len(nodes)} node(s) in routes.json; join them with routes link.")
        return
    if args and args[0] == "unnode":
        if len(args) < 2:
            die('usage: wl.py routes unnode "NAME"')
        nodes = load_nodes()
        keep = [p for p in nodes if p["name"].lower() != args[1].lower()]
        links = [l for l in load_links() if args[1].lower() not in (l["a"].lower(), l["b"].lower())]
        gone = len(load_links()) - len(links)
        save_routes(nodes=keep, links=links)
        print(f"Removed {len(nodes) - len(keep)} node(s) and {gone} link(s) to it.")
        return
    if args and args[0] == "unlink":
        if len(args) < 3:
            die('usage: wl.py routes unlink "ZONE A" "ZONE B"')
        links = load_links()
        keep = [l for l in links if {l["a"].lower(), l["b"].lower()} != {args[1].lower(), args[2].lower()}]
        save_links(keep)
        print(f"Removed {len(links) - len(keep)} link(s).")
        return
    to, char, rest = None, None, []
    i = 0
    while i < len(args):
        if args[i] == "--to" and i + 1 < len(args):
            to = args[i + 1]; i += 2; continue
        if args[i] == "--char" and i + 1 < len(args):
            char = args[i + 1]; i += 2; continue
        rest.append(args[i]); i += 1
    db, _ = load_db()
    key = resolve_char(char, db)
    g, exits = route_graph(db, key)
    text = " ".join(rest)
    if to:
        if not text:
            die("usage: wl.py routes FROM --to TO")
        a, b = find_zone(g, text), find_zone(g, to, soft=True)
        if b is None:
            print(f"# Nothing recorded for '{to}' yet: no walked crossing, game route point, known flight or link reaches it.")
            near = [e for e in exits if (e.get("zone") or "").lower() == a]
            for e in near:
                print(f"- route point in {g[a]['name']} {e.get('x')}, {e.get('y')}: \"{e.get('text') or '?'}\"")
            print("Super-track a quest whose objective is there: the game's arrow shows the zone exit, and the addon"
                  " records it (and the crossing once walked). Then /wl sync.")
            return
        import heapq
        dist, prev, pq = {a: 0.0}, {}, [(0.0, a)]
        while pq:
            d, k = heapq.heappop(pq)
            if k == b:
                break
            if d > dist.get(k, 1e9):
                continue
            for o, kind, detail, cost, guess in g[k]["edges"]:
                nd = d + cost
                if nd < dist.get(o, 1e9):
                    dist[o], prev[o] = nd, (k, kind, detail, cost, guess)
                    heapq.heappush(pq, (nd, o))
        if b not in dist:
            print(f"# No known route from {g[a]['name']} to {g[b]['name']} yet.")
            near = [e for e in exits if (e.get("zone") or "").lower() == a]
            if near:
                print(f"Game route points recorded in {g[a]['name']}:")
                for e in near:
                    print(f"- {e.get('x')}, {e.get('y')}: \"{e.get('text') or '?'}\" (toward {', '.join(e.get('toward') or {}) or '?'})")
            print("Super-track a quest whose objective is in the target zone: the game's arrow routes through zone exits,"
                  " and the addon records each one. Walked crossings are recorded too.")
            return
        legs, k = [], b
        while k != a:
            p, kind, detail, cost, guess = prev[k]
            legs.append((g[p]["name"], g[k]["name"], kind, detail, cost, guess))
            k = p
        print(f"# Route {g[a]['name']} -> {g[b]['name']} ({len(legs)} leg(s); flights are {key.split('-')[0]}'s).")
        for n, (x, y, kind, detail, _, _) in enumerate(reversed(legs), 1):
            print(f"{n}. {x} -> {y}: {detail}")
        total, unknown = sum(l[4] for l in legs), sum(1 for l in legs if l[5])
        print(f"About {total:.0f} min" + (f", but {unknown} of {len(legs)} leg(s) not timed (guessed)" if unknown else ", all timed")
              + ". Riding inside each zone isn't counted.")
        print("Walked and game-route coordinates are safe for waypoints; hand-entered links are as good as their note.")
        return
    zone = find_zone(g, text) if text else None
    crossings = [r for r in ((db or {}).get("crossings") or {}).values()
                 if not zone or zone in ((r.get("fromZone") or "").lower(), (r.get("toZone") or "").lower())]
    ex = [e for e in exits if not zone or (e.get("zone") or "").lower() == zone]
    nodes = [p for p in load_nodes() if not zone or zone in (p["zone"].lower(), p["name"].lower())]
    here = {zone} | {p["name"].lower() for p in nodes}
    links = [l for l in load_links() if not zone or here & {l["a"].lower(), l["b"].lower()}]
    print(f"# Zone connections{' for ' + g[zone]['name'] if zone else ''}: {len(crossings)} walked, {len(ex)} game route point(s),"
          f" {len(links)} hand-entered. Coordinates are 0-100 on each zone's map.")
    if crossings:
        print("\n## Walked crossings (last spot in the old zone -> first in the new)")
        for r in sorted(crossings, key=lambda r: (r.get("fromZone") or "", r.get("toZone") or "")):
            for s in sorted(r.get("spots") or [], key=lambda s: -(s.get("n") or 1)):
                print(f"- {r.get('fromZone')} {s.get('fx')}, {s.get('fy')} -> {r.get('toZone')} {s.get('tx')}, {s.get('ty')}"
                      f"  x{s.get('n') or 1}, last {ago(s.get('t'))}{'  (passing by boat or zeppelin: not a stop, not walkable)' if s.get('ride') else ''}")
    if ex:
        print("\n## Game route points (from quest routing: zone exits, roads, portals)")
        for e in sorted(ex, key=lambda e: (e.get("zone") or "", e.get("x") or 0)):
            tw = ", ".join(sorted(e.get("toward") or {}))
            print(f"- {e.get('zone')} {e.get('x')}, {e.get('y')} [map {e.get('map')}]: \"{e.get('text') or '?'}\""
                  f"{' toward ' + tw if tw else ''}, seen {ago(e.get('t'))}")
    if nodes:
        print("\n## Places (routes.json)")
        for p in nodes:
            print(f"- {p['name']}: {p['zone']} {p['x']}, {p['y']} [map {p['map']}]{' (' + p['note'] + ')' if p.get('note') else ''}")
    if links:
        print("\n## Hand-entered (routes.json)")
        for l in links:
            print(f"- {l['a']} <-> {l['b']}: {l.get('how')}{' (' + l['note'] + ')' if l.get('note') else ''}")
    trips = [t for t in ((db or {}).get("trips") or {}).values()
             if t.get("n") and (not zone or any(FLIGHT_ZONE_ALIASES.get(z, z) == zone for z in
                                (t["from"].lower().rsplit(", ", 1)[-1], t["to"].lower().rsplit(", ", 1)[-1])))]
    if trips:
        print("\n## Timed flights and boats (average)")
        for t in sorted(trips, key=lambda t: (t.get("kind"), t["from"], t["to"])):
            spread = f" ({mins(t['min'])}-{mins(t['max'])})" if t["n"] > 1 else ""
            wait = f", wait {mins(t['wait'] / t['waitN'])}" if t.get("waitN") else ""
            print(f"- {'fly' if t['kind'] == 'fly' else 'boat or zeppelin'}: {t['from']} -> {t['to']}: {mins(t['total'] / t['n'])}{spread}"
                  f"{wait}, {t['n']}x, last {ago(t.get('t'))}")
    stats = (db or {}).get("routeStats") or {}
    if stats and not zone:
        print("\nRecorder: " + ", ".join(f"{k} {v}" for k, v in sorted(stats.items()))
              + " (zone changes kept: walk, ride; dropped: flight, ghost, gap, loading, jump; exitScans = quest-route reads)")
    if not (crossings or ex or links or trips or nodes):
        print("Nothing recorded yet: the addon records crossings and route points as the player travels; /wl sync to read them.")


def cmd_vendors(args):
    """vendors [TEXT] [--item TEXT]: vendors the addon has seen, on any character."""
    item = None
    rest = []
    i = 0
    while i < len(args):
        if args[i] == "--item" and i + 1 < len(args):
            item = args[i + 1].lower()
            i += 2
            continue
        rest.append(args[i])
        i += 1
    db, _ = load_db()
    vs = list(((db or {}).get("vendors") or {}).values())
    if not vs:
        die("no vendors recorded yet: open a merchant window in game, then /wl sync")
    if item:
        hits = [(x, v) for v in vs for x in (v.get("items") or []) if item in (x.get("name") or "").lower()]
        hits.sort(key=lambda h: (h[0].get("name") or "", h[0].get("price") or 0))
        print(f"# '{item}' at {len(hits)} vendor listing(s)")
        for x, v in hits:
            print(f"- {vendor_item_line(x)}  -- {vendor_where(v)} (seen {ago(v.get('t'))})")
        return
    text = " ".join(rest).lower()
    shown = [v for v in vs if not text or text in " ".join(str(v.get(k) or "") for k in ("npc", "zone", "subzone")).lower()]
    shown.sort(key=lambda v: (v.get("zone") or "", v.get("npc") or ""))
    if not text:
        print(f"# {len(vs)} vendor(s) seen. Use: vendors NAME-OR-ZONE for stock, vendors --item TEXT to find an item")
        for v in shown:
            print(f"- {vendor_where(v)}: {len(v.get('items') or [])} items (seen {ago(v.get('t'))}, by {v.get('by')})")
        return
    if not shown:
        die(f"no vendor matches '{text}'")
    for v in shown:
        print(f"## {vendor_where(v)}  (seen {ago(v.get('t'))}, by {v.get('by')})")
        for x in v.get("items") or []:
            print(f"- {vendor_item_line(x)}")
        print()


def parse_coins(s):
    """'1g50s', '75s', '20c' or plain copper -> copper."""
    s = s.strip().lower()
    if s.isdigit():
        return int(s)
    m = re.fullmatch(r"(?:(\d+)g)?\s*(?:(\d+)s)?\s*(?:(\d+)c)?", s)
    if not m or not any(m.groups()):
        die(f"can't read amount '{s}': use e.g. 1g50s, 75s or copper")
    g, sv, c = (int(v or 0) for v in m.groups())
    return g * 10000 + sv * 100 + c


AH_CUT = 0.05  # the auction house keeps 5% of the sale (deposit not counted)


def ah_cities(db):
    """City -> {id: (copper, time seen)} from the per-city AH books, and city -> info (neutral, t)."""
    books = {}
    for city, b in ((db or {}).get("ahPrices") or {}).items():
        books[city] = {int(k): (e["p"], e.get("t")) for k, e in (b or {}).items() if isinstance(e, dict) and e.get("p")}
    return books, ((db or {}).get("ahCities") or {})


def faction_book(db):
    """Item id -> (copper, age in days, city): newest price seen at a faction (non-neutral) AH."""
    books, info = ah_cities(db)
    out, now = {}, time.time()
    for city, b in books.items():
        if (info.get(city) or {}).get("neutral"):
            continue
        for i, (p, t) in b.items():
            if i not in out or (t or 0) > (out[i][3] or 0):
                out[i] = (p, int((now - t) // 86400) if t else None, city, t)
    return {i: r[:3] for i, r in out.items()}


def ah_book(db):
    """Item id -> (AH copper, age in days or None). Your faction's AH first (per-city books), then
    Auctionator's merged price (which a neutral AH visit can overwrite), then prices on vendor stock."""
    book = {}
    for k, e in ((db or {}).get("prices") or {}).items():
        if isinstance(e, dict) and e.get("p"):
            book[int(k)] = (e["p"], e.get("a"))
    for v in ((db or {}).get("vendors") or {}).values():
        for x in v.get("items") or []:
            if x.get("id") and x.get("ah") and x["id"] not in book:
                book[x["id"]] = (x["ah"], x.get("ahAge"))
    for i, (p, age, _city) in faction_book(db).items():
        book[i] = (p, age)
    return book


def item_names(db):
    """Item id -> name, from vendor stock and recorded recipes and reagents."""
    names = {}
    for v in ((db or {}).get("vendors") or {}).values():
        for x in v.get("items") or []:
            if x.get("id") and x.get("name"):
                names[x["id"]] = x["name"]
    for c in ((db or {}).get("chars") or {}).values():
        for prof in (c.get("recipes") or {}).values() if isinstance(c.get("recipes"), dict) else ():
            for r in prof.get("list") or []:
                if r.get("id") and r.get("name"):
                    names.setdefault(r["id"], r["name"])
                for g in r.get("reagents") or []:
                    if g.get("id") and g.get("name"):
                        names[g["id"]] = g["name"]

    def walk(o):  # bags, bank, mail, loot: any record with an id and a name
        if isinstance(o, dict):
            i, n = o.get("id"), o.get("name")
            if isinstance(i, int) and isinstance(n, str) and n:
                names.setdefault(i, n)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk((db or {}).get("chars") or {})
    return names


def cmd_ah(args):
    """ah [TEXT|ID]: AH prices by city. No argument lists the AHs seen; TEXT or ID shows each city's price."""
    db, _ = load_db()
    books, info = ah_cities(db)
    if not books:
        print("No per-city AH prices yet: they are recorded when the AH window closes (needs Auctionator).")
        return
    now = time.time()
    if not args:
        for city in sorted(books):
            i = info.get(city) or {}
            kind = "neutral" if i.get("neutral") else (i.get("faction") or "faction")
            print(f"- {city} ({kind}): {len(books[city])} prices, last visit {ago(i.get('t'))}, "
                  f"{i.get('last', 0)} updated then")
        return
    q = " ".join(args).lower()
    names = item_names(db)
    ids = [int(q)] if q.isdigit() else [i for i, n in names.items() if q in n.lower()]
    merged = (db or {}).get("prices") or {}
    shown = 0
    for i in sorted(ids, key=lambda i: names.get(i, "")):
        rows = [(city, b[i]) for city, b in books.items() if i in b]
        m = merged.get(i) or merged.get(str(i))
        if not rows and not m:
            continue
        shown += 1
        print(f"{names.get(i, '?')} #{i}")
        seen_kind = set()
        for city, (p, t) in sorted(rows, key=lambda r: -(r[1][1] or 0)):
            kind = "neutral" if (info.get(city) or {}).get("neutral") else "faction"
            age = int((now - t) // 86400) if t else None
            # One faction's cities share one AH, as do the neutral ones: only the newest scan is current.
            old = ", older scan of the same AH" if kind in seen_kind else ""
            seen_kind.add(kind)
            print(f"   {city} ({kind}): {coins(p)}{seen_ago(age).replace(', AH', '')}{old}")
        if m and isinstance(m, dict) and m.get("p"):
            print(f"   Auctionator latest (any AH): {coins(m['p'])}{seen_ago(m.get('a')).replace(', AH', '')}")
    if not shown:
        print(f"No AH price for '{q}'.")


def quest_needs(db):
    """Lowercase item name -> ['Char: quest title', ...] for unfinished quest objectives."""
    need = {}
    for name, c in ((db or {}).get("chars") or {}).items():
        for q in ((c.get("snapshot") or {}).get("quests") or []):
            if q.get("complete"):
                continue
            for o in q.get("obj") or []:
                m = re.match(r"\[ \]\s+\d+/\d+\s+(.+)$", str(o))
                if m:
                    need.setdefault(m.group(1).strip().lower(), []).append(f"{name}: {q.get('title')}")
    return need


def seen_ago(age):
    return "" if age is None else (", AH seen today" if age == 0 else f", AH seen {age}d ago")


NEUTRAL_CUT = 0.15  # classic: the neutral (goblin) AH keeps 15% of the sale, and deposits are higher


def suggest_listing(p):
    """A listing price just under p: about 3% under, rounded down to a clean coin."""
    x = p * 0.97
    step = 100 if x >= 10000 else (10 if x >= 500 else 1)  # silver steps over 1g, 10c over 5s
    return max(1, int(x // step) * step)


def flips_arb(db, min_profit, show_all):
    """Same item, two AHs: buy where it's cheap, list just under the other AH's lowest price."""
    books, info = ah_cities(db)
    names, now = item_names(db), time.time()
    best = {}  # (id, kind) -> (price, age, city), cheapest per kind
    for city, b in books.items():
        kind = "neutral" if (info.get(city) or {}).get("neutral") else "faction"
        for i, (p, t) in b.items():
            age = int((now - t) // 86400) if t else None
            k = (i, kind)
            if k not in best or p < best[k][0]:
                best[k] = (p, age, city)
    rows = []
    for (i, kind), (p, age, city) in best.items():
        if kind != "faction" or (i, "neutral") not in best:
            continue
        np, nage, ncity = best[(i, "neutral")]
        for buy, bage, bcity, sell, sage, scity, cut in ((p, age, city, np, nage, ncity, NEUTRAL_CUT),
                                                        (np, nage, ncity, p, age, city, AH_CUT)):
            lst = suggest_listing(sell)
            profit = lst * (1 - cut) - buy
            if profit >= min_profit:
                rows.append((profit, i, buy, bage, bcity, sell, sage, scity, lst, cut))
    print(f"\n## Between AHs: buy where cheap, list ~3% under the other AH's lowest "
          f"(faction cut {int(AH_CUT * 100)}%, neutral {int(NEUTRAL_CUT * 100)}%; deposits not counted)")
    if not books:
        print("(no per-city AH prices yet: visit each AH once after a /reload, with Auctionator)")
        return
    if not rows:
        print("(nothing: an item needs a price at both a faction and a neutral AH)")
        return
    rows.sort(key=lambda r: -r[0])
    for profit, i, buy, bage, bcity, sell, sage, scity, lst, cut in rows[:None if show_all else 20]:
        stale = "  [old price: check before buying]" if max(bage or 0, sage or 0) >= 3 else ""
        print(f"- +{coins(int(profit))} each: {names.get(i, '?')} #{i}: buy {bcity} ~{coins(buy)}"
              f"{seen_ago(bage).replace(', AH', '')}, list in {scity} at {coins(lst)} "
              f"(lowest there {coins(sell)}{seen_ago(sage).replace(', AH', '')}){stale}")
    print("Lowest listings aren't sales: one overpriced listing that never sells looks like a margin. "
          "Check how many are up before buying in bulk.")


def cmd_flips(args):
    """flips [--min AMOUNT] [--recipes] [--crafts] [--arb] [--all]: what to buy from vendors (or craft) and sell on the AH.
    --arb: the same item bought at one AH (faction or neutral) and listed at the other.
    Vendor side: recipes, limited stock, quest items your characters still need, and reagents few vendors stock.
    Craft side: known recipes whose product sells for more than its reagents cost. --all adds unlimited stock."""
    min_profit, recipes_only, show_all = 1, "--recipes" in args, "--all" in args
    crafts_only = "--crafts" in args
    if "--min" in args:
        i = args.index("--min")
        if i + 1 >= len(args):
            die("--min needs an amount, e.g. --min 50s")
        min_profit = parse_coins(args[i + 1])
    db, _ = load_db()
    if "--arb" in args:
        flips_arb(db, min_profit, show_all)
        return
    vs = list(((db or {}).get("vendors") or {}).values())
    book, needs = ah_book(db), quest_needs(db)
    sellers, buy = {}, {}  # item id -> vendors that stock it; cheapest unlimited unit price
    for v in vs:
        for x in v.get("items") or []:
            if not x.get("id") or not x.get("price") or x.get("altCost"):
                continue
            sellers.setdefault(x["id"], set()).add(v.get("npc"))
            if x.get("limited") is None:
                unit = x["price"] / (x.get("stack") or 1)
                buy[x["id"]] = min(unit, buy.get(x["id"], unit))
    print(f"# AH prices: your faction's AH where seen (per-city book), else Auctionator's last scan "
          f"(maybe a neutral AH); less the {int(AH_CUT * 100)}% cut, deposit not counted.")
    if not crafts_only:
        best, unpriced = {}, {}
        for v in vs:
            for x in v.get("items") or []:
                if x.get("bind") in ("BoP", "Quest") or x.get("altCost") or not x.get("price"):
                    continue
                if recipes_only and x.get("type") != "Recipe":
                    continue
                key = x.get("id") or x.get("name")
                if x.get("limited") == 0 and not show_all:
                    continue
                why = []
                if x.get("type") == "Recipe":
                    why.append("recipe")
                if x.get("limited") is not None:
                    why.append(f"limited: {x['limited']} left (restocks)")
                quest = needs.get((x.get("name") or "").lower())
                if quest:
                    why.append("quest item: " + "; ".join(quest))
                n = len(sellers.get(x.get("id"), ()))
                if not x.get("slot") and n <= 2 and x.get("type") not in ("Consumable",):
                    why.append(f"stocked by {n} vendor(s) you've seen")
                # Unlimited stock anyone can buy (white vendor gear, say) only "sells" for more on the AH as
                # unsold listings: keep it only with a reason someone would pay for convenience.
                if not why and not show_all:
                    continue
                cost = x["price"] / (x.get("stack") or 1)
                ah = (book.get(x.get("id")) or (None,))[0] or x.get("ah")
                if not ah:
                    if x.get("type") == "Recipe" or x.get("limited") is not None or quest:
                        unpriced.setdefault(key, (x, v))
                    continue
                profit = ah * (1 - AH_CUT) - cost
                if key not in best or cost < best[key][3]:
                    best[key] = (profit, x, v, cost, ah, why)
        unpriced = {k: r for k, r in unpriced.items() if k not in best}  # priced at another vendor
        rows = sorted((r for r in best.values() if r[0] >= min_profit), key=lambda r: -r[0])
        print("\n## Buy from a vendor, sell on the AH")
        if not rows:
            print("(none found: AH prices are recorded when a merchant window opens, so revisit vendors after an AH scan)")
        for profit, x, v, cost, ah, why in rows:
            age = (book.get(x.get("id")) or (0, None))[1] if x.get("id") in book else x.get("ahAge")
            print(f"- +{coins(int(profit))} each: {x.get('name')} #{x.get('id')}, buy {coins(int(cost))}, "
                  f"AH ~{coins(ah)}{seen_ago(age)} [{'; '.join(why) or 'unlimited'}]  -- {vendor_where(v)} (seen {ago(v.get('t'))})")
        if unpriced:
            print(f"\n## No AH price yet ({len(unpriced)}): recipes, limited stock and quest items to look up")
            todo = sorted(unpriced.values(), key=lambda r: (not needs.get((r[0].get("name") or "").lower()),
                                                            r[0].get("type") != "Recipe", r[0].get("name") or ""))
            for x, v in todo[:15 if not show_all else None]:
                print(f"- {vendor_item_line(x)}  -- {vendor_where(v)}")
            if len(todo) > 15 and not show_all:
                print(f"- ... {len(todo) - 15} more (--all lists them)")
    if recipes_only:
        return
    print("\n## Craft and sell: known recipes, reagents at the cheaper of vendor and AH price")
    found = False
    for cname, c in sorted(((db or {}).get("chars") or {}).items()):
        rows, missing = [], 0
        for prof, r in ((c.get("recipes") or {}).items() if isinstance(c.get("recipes"), dict) else []):
            for x in r.get("list") or []:
                if not x.get("id") or x["id"] not in book:
                    continue
                cost, src, ok = 0, [], True
                for rg in x.get("reagents") or []:
                    opts = [p for p in (buy.get(rg.get("id")), (book.get(rg.get("id")) or (None,))[0]) if p]
                    if not opts:
                        ok = False
                        break
                    unit = min(opts)
                    cost += unit * (rg.get("count") or 1)
                    src.append(f"{rg.get('count')}x {rg.get('name')} {'vendor' if unit == buy.get(rg.get('id')) else 'AH'}")
                if not ok:
                    missing += 1
                    continue
                made = x.get("made") or 1
                ah, age = book[x["id"]]
                profit = ah * made * (1 - AH_CUT) - cost
                if profit >= min_profit:
                    rows.append((profit, prof, x, ah, age, made, cost, src))
        if not rows:
            continue
        found = True
        rows.sort(key=lambda r: -r[0])
        print(f"### {cname}" + (f" ({missing} recipe(s) skipped: a reagent has no price)" if missing else ""))
        for profit, prof, x, ah, age, made, cost, src in rows[:12]:
            mk = f" x{made}" if made > 1 else ""
            print(f"- +{coins(int(profit))}: {x.get('name')}{mk} ({prof}, {x.get('diff')}), sells ~{coins(ah)}{seen_ago(age)}, "
                  f"mats {coins(int(cost))}: {', '.join(src)}")
    if not found:
        print("(none yet: open each profession window after an AH scan, then /wl sync)")


def cmd_trainers(args):
    """trainers [TEXT] [--all]: trainer lists the addon has seen. TEXT filters by NPC, zone or skill name."""
    show_all = "--all" in args
    text = " ".join(a for a in args if not a.startswith("--")).lower()
    db, _ = load_db()
    ts = list(((db or {}).get("trainers") or {}).values())
    if not ts:
        die("no trainers recorded yet: open a trainer window in game, then /wl sync")
    ts.sort(key=lambda t: (t.get("zone") or "", t.get("npc") or ""))
    if not text:
        print(f"# {len(ts)} trainer(s) seen. Use: trainers NAME-OR-ZONE for the list (--all includes known skills)")
        for t in ts:
            n = {}
            for e in t.get("list") or []:
                n[e.get("state")] = n.get(e.get("state"), 0) + 1
            counts = ", ".join(f"{v} {k}" for k, v in sorted(n.items()))
            print(f"- {vendor_where(t)}: {counts} (seen {ago(t.get('t'))}, by {t.get('by')} at level {t.get('level')})")
        return
    by_npc = [t for t in ts if text in " ".join(str(t.get(k) or "") for k in ("npc", "zone", "subzone")).lower()]
    if by_npc:
        for t in by_npc:
            print(f"## {vendor_where(t)}  (seen {ago(t.get('t'))}, by {t.get('by')} at level {t.get('level')})")
            group = None
            for e in t.get("list") or []:
                if e.get("state") == "known" and not show_all:
                    continue
                if e.get("group") != group:
                    group = e.get("group")
                    if group:
                        print(f"  {group}:")
                print("  - " + trainer_line(e))
            print()
        return
    hits = [(e, t) for t in ts for e in (t.get("list") or []) if text in (e.get("name") or "").lower()]
    if not hits:
        die(f"no trainer or skill matches '{text}'")
    for e, t in hits:
        print(f"- {trainer_line(e)}  -- {vendor_where(t)}")


def trainer_line(e):
    bits = [e.get("state") or "?"]
    if e.get("cost"):
        bits.append(coins(e["cost"]))
    if e.get("level"):
        bits.append(f"level {e['level']}")
    if e.get("skill"):
        bits.append(f"needs {e['skill']} {e.get('skillRank') or ''}".rstrip())
    rank = f" ({e['rank']})" if e.get("rank") else ""
    return f"{e.get('name')}{rank}: {', '.join(bits)}"


def cmd_mats(args):
    """mats [CHAR] RECIPE [N] [RECIPE [N]...] [--buy]: everything N crafts of a recipe need, with the
    character's own known recipes for intermediate parts (Bronze Tube, Whirring Bronze Gizmo...) expanded,
    stock in bags, bank and mailbox used first, and what's still short with vendor and AH prices.
    --buy: buy intermediate parts instead of crafting them (expand nothing)."""
    no_craft = "--buy" in args
    args = [a for a in args if not a.startswith("--")]
    db, _ = load_db()
    chars = (db or {}).get("chars") or {}
    key = None
    if args and any(args[0].lower() in (k.lower(), k.lower().split("-")[0], first_name(k).lower()) for k in chars):
        key, args = resolve_char(args[0], db), args[1:]
    key = key or resolve_char(None, db)
    c = chars.get(key) or {}
    recipes = {}  # product item id -> recipe; and name -> recipe
    by_name = {}
    for prof, r in (c.get("recipes") or {}).items():
        for x in (r or {}).get("list") or []:
            x = dict(x, prof=prof)
            if x.get("id"):
                recipes[x["id"]] = x
            by_name[(x.get("name") or "").lower()] = x
    if not by_name:
        die(f"{key} has no recorded recipes: open each profession window in game, then /wl sync")
    # Parse "Name [N]" pairs. Names may be several words; a bare number ends a name.
    wants, words = [], []
    def flush(n=1):
        if words:
            wants.append((" ".join(words), n))
            words.clear()
    for a in args:
        m = re.fullmatch(r"x?(\d+)", a.lower())
        if m and words:
            flush(int(m.group(1)))
        else:
            words.append(a)
    flush()
    if not wants:
        die("usage: mats [CHAR] RECIPE [N] [RECIPE [N]...]   e.g. mats Prodigy Ornate Spyglass 5")
    def find(name):
        low = name.lower()
        if low in by_name:
            return by_name[low]
        hits = [x for n, x in by_name.items() if low in n]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            die(f"{key} doesn't know a recipe matching {name!r}")
        die(f"{name!r} matches several recipes: " + ", ".join(sorted(x["name"] for x in hits)))
    inv = inv_record(c)
    stock = {}
    for where in ("bags", "bank", "mail"):
        for k, e in (inv.get(where) or {}).items():
            stock.setdefault(int(k), {"bags": 0, "bank": 0, "mail": 0})[where] += e["n"]
    left = {i: sum(s.values()) for i, s in stock.items()}  # unreserved stock, used as parts are claimed
    crafts, base, names, used = {}, {}, {}, {}
    def need(item_id, name, n, depth=0):
        names[item_id] = name
        take = min(left.get(item_id, 0), n)
        left[item_id] = left.get(item_id, 0) - take
        used[item_id] = used.get(item_id, 0) + take
        n -= take
        if n <= 0:
            return
        r = recipes.get(item_id)
        if r and not no_craft and depth < 8:
            crafts[item_id] = crafts.get(item_id, 0) + n
            for rg in r.get("reagents") or []:
                need(rg.get("id"), rg.get("name"), n * (rg.get("count") or 1), depth + 1)
        else:
            base[item_id] = base.get(item_id, 0) + n
    top = []
    for name, n in wants:
        r = find(name)
        top.append((r, n))
        for rg in r.get("reagents") or []:
            need(rg.get("id"), rg.get("name"), n * (rg.get("count") or 1))
    book = ah_book(db)
    vend = {}
    for v in ((db or {}).get("vendors") or {}).values():
        for x in v.get("items") or []:
            if x.get("id") in base and x.get("price") and not x.get("altCost") and x.get("limited") is None:
                unit = x["price"] / (x.get("stack") or 1)
                if x["id"] not in vend or unit < vend[x["id"]][0]:
                    vend[x["id"]] = (unit, v)
    bank_t, mail_t = inv.get("bankT"), inv.get("mailT")
    print(f"# Materials for {key} (snapshot {ago(inv.get('t'))}; bank as of {ago(bank_t) if bank_t else 'never'}, "
          f"mailbox as of {ago(mail_t) if mail_t else 'never'}). Each craft is assumed to make 1.")
    for r, n in top:
        prof = r.get("prof")
        rank = ((c.get("recipes") or {}).get(prof) or {}).get("rank")
        print(f"- {n}x {r['name']} [{r.get('diff')}] ({prof} {rank})")
    if crafts:
        print("\n## Make first (your own recipes, after using stock)")
        for i, n in crafts.items():
            print(f"- {n}x {names.get(i) or '#' + str(i)} [{recipes[i].get('diff')}]")
    print("\n## Have (used from stock)")
    shown = False
    for i, n in sorted(used.items(), key=lambda t: names.get(t[0]) or ""):
        if n <= 0:
            continue
        s = stock.get(i) or {}
        where = ", ".join(f"{s[w]} {w}" for w in ("bags", "bank", "mail") if s.get(w))
        print(f"- {n}x {names.get(i)} (have {where})")
        shown = True
    if not shown:
        print("- nothing")
    print("\n## Still short")
    if not base:
        print("- nothing: you have it all" + (" (take it out of the bank first)" if any(
            (stock.get(i) or {}).get("bank") for i in used) else ""))
        return
    total = 0
    for i, n in sorted(base.items(), key=lambda t: names.get(t[0]) or ""):
        bits = []
        if i in vend:
            unit, v = vend[i]
            total += unit * n
            bits.append(f"vendor {coins(int(unit * n))} ({vendor_where(v)})")
        if i in book:
            p, age = book[i]
            seen = "" if age is None else (" (seen today)" if age == 0 else f" (seen {age}d ago)")
            bits.append(f"AH ~{coins(int(p * n))}{seen}")
        print(f"- {n}x {names.get(i) or '#' + str(i)}: " + ("; ".join(bits) or "no vendor or AH price seen"))
    if total:
        print(f"Vendor total for what vendors sell: {coins(int(total))}")


def cmd_find(args):
    """find TEXT|ID [TEXT|ID...]: which characters hold an item, and where: bags, bank, mailbox (as of the last
    time each was opened) and worn gear. TEXT matches part of the item name, case ignored; a number is an item ID."""
    terms = [a for a in args if not a.startswith("--")]
    if not terms:
        die("usage: find TEXT|ID [TEXT|ID...]   e.g. find heavy leather   (several words are one name; quote to be safe)")
    # Bare numbers are IDs; the remaining words form one name (so `find heavy leather` works unquoted).
    ids = {int(a) for a in terms if a.isdigit()}
    text = " ".join(a for a in terms if not a.isdigit()).lower()
    db, _ = load_db()
    chars = (db or {}).get("chars") or {}
    book = ah_book(db)
    hits = {}  # (item id, name) -> {"name", "rows": [(char, where, n)]}; suffixed items share an ID
    for key in sorted(chars):
        inv = inv_record(chars[key])
        places = [(w, inv.get(w) or {}) for w in ("bags", "bank", "mail")]
        worn = {}
        for slot, e in (inv.get("equipment") or {}).items():
            if e.get("id") is not None:
                worn.setdefault(f"{e['id']}|{e.get('name')}", {"name": e.get("name"), "n": 0})["n"] += 1
        # The bags themselves: worn bag slots, and bank bag slots as of the last bank visit.
        c = chars[key]
        for e in (c.get("snapshot") or {}).get("bagFrames") or []:
            if e.get("id") is not None:
                worn.setdefault(str(e["id"]), {"name": e.get("name"), "n": 0})["n"] += 1
        bank_bags = {}
        for e in (c.get("bank") or {}).get("bagFrames") or []:
            if e.get("id") is not None:
                bank_bags.setdefault(str(e["id"]), {"name": e.get("name"), "n": 0})["n"] += 1
        places.append(("bank bag slot", bank_bags))
        places.append(("worn", worn))
        for where, items in places:
            for k, e in items.items():
                name = e.get("name") or ""
                iid = int(str(k).split("|")[0])
                if iid in ids or (text and text in name.lower()):
                    h = hits.setdefault((iid, name), {"name": name, "id": iid, "rows": []})
                    h["rows"].append((key, where, e["n"]))
    if not hits:
        print(f"No character holds an item matching {' '.join(terms)!r} (bags, bank, mailbox, worn gear).")
        return
    print(f"# Items matching {' '.join(terms)!r} on {len(chars)} character(s). Bank and mailbox are as of the last time each was opened.")
    for (i, _), h in sorted(hits.items(), key=lambda t: t[1]["name"]):
        total = sum(n for _, _, n in h["rows"])
        price = ""
        if i in book:
            p, age = book[i]
            price = f", AH ~{coins(int(p))}" + ("" if age is None else (" seen today" if age == 0 else f" seen {age}d ago"))
        print(f"\n{h['name']} #{i}: {total} in all{price}")
        by_char = {}
        for key, where, n in h["rows"]:
            by_char.setdefault(key, []).append(f"{n} {where}")
        for key, bits in by_char.items():
            c = chars[key]
            t = {"bank": (c.get("bank") or {}).get("t"), "mail": (c.get("mail") or {}).get("t")}
            bits = [b + (f" ({ago(t[b.split()[1]])})" if b.split()[1] in t and t[b.split()[1]] else "") for b in bits]
            print(f"  - {key}: " + ", ".join(bits))


def cmd_bags(args):
    """bags: every character's worn bags (size, free slots), smallest total first: who needs bigger bags."""
    db, _ = load_db()
    chars = (db or {}).get("chars") or {}
    rows = []
    for key, c in chars.items():
        s = c.get("snapshot") or {}
        fr = s.get("bagFrames")
        rows.append((sum(e.get("slots") or 0 for e in fr) if fr else 9999, key, s, fr))
    print("# Worn bags by character, fewest slots first. Bags under 10 slots are worth replacing with a Small Silk Pack.")
    for total, key, s, fr in sorted(rows):
        line = bag_frames_line(fr) or "not recorded yet (/wl sync on this character)"
        small = [e.get("name") for e in fr or [] if e.get("bag") != 0 and not e.get("family") and (e.get("slots") or 0) < 10]
        empty = (4 - len([e for e in fr or [] if e.get("bag") not in (0, None) and not e.get("family")])) if fr else 0
        hint = []
        if empty > 0:
            hint.append(f"{empty} empty bag slot(s)")
        if small:
            hint.append("small: " + ", ".join(small))
        print(f"- {key} (level {s.get('level')}): {line}" + (f"  << {'; '.join(hint)}" if hint else ""))


COMMANDS = {"bags": cmd_bags, "gear": cmd_gear, "changes": cmd_changes, "mats": cmd_mats, "find": cmd_find, "status": cmd_status, "chars": cmd_chars, "done": cmd_done, "goal": cmd_goal, "show": cmd_show,
            "clear": cmd_clear, "render": lambda a: print(f"Inbox.lua: {render_inbox()} goal(s)"),
            "check": cmd_check, "setup": cmd_setup, "install": cmd_setup, "loot": cmd_loot, "chat": cmd_chat,
            "combat": cmd_combat, "verdict": cmd_verdict, "brief": cmd_brief, "guild": cmd_guild, "talents": cmd_talents, "vendors": cmd_vendors, "flips": cmd_flips, "ah": cmd_ah, "trainers": cmd_trainers, "nodes": cmd_nodes, "routes": cmd_routes, "quests": cmd_quests, "runs": cmd_runs,
            "prompt": lambda a: print(coach_prompt(), end="")}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(0 if len(sys.argv) < 2 else 1)
    COMMANDS[sys.argv[1]](sys.argv[2:])
