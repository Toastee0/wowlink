"""WowLink spin bridge: turns wheel spins into steps on a character's WowLink goal, and reports back.
Python 3.9+, standard library only. Runs next to tools/wl.py, on the PC that plays the game.

  python tools/bridge.py                                watch for spins and results (Ctrl+C stops it)
  python tools/bridge.py --once                         one pass, then exit
  python tools/bridge.py status                         the spins it knows about
  python tools/bridge.py spin "CHAR" TYPE [k=v ...]     write a test spin, e.g.  spin "Mira Dawnfield" level gain=1
  python tools/bridge.py cancel ID                      write a cancel line
  Any of them: --dir FOLDER   (default %LOCALAPPDATA%\\WowLink\\bridge, or $WOWLINK_BRIDGE)

spinlog.txt (written by Streamer.bot, only read here) and spinquestresults.txt (written here) hold one
JSON object per line. docs/spin-bridge.md has the format.

The game loads a goal and saves progress only on a reload, so the player types /wl sync to see a new
spin and again to report it done. Nothing here touches the game: it reads and writes files.
"""
import hashlib
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wl  # noqa: E402

POLL = 2.0
MAX_STEPS = 12
SLOT = wl.DEFAULT_SLOT
FINAL = ("complete", "cancelled", "rejected")
ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
SPIN_KEYS = {"id", "character", "type", "label"}


class Reject(Exception):
    pass


def bridge_dir():
    if os.environ.get("WOWLINK_BRIDGE"):
        return Path(os.environ["WOWLINK_BRIDGE"])
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local" / "share") / "WowLink" / "bridge"


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def clean(v, n):
    """Display text only: one line, no WoW markup (| starts colors, links and textures), limited length."""
    v = re.sub(r"\s+", " ", "".join(ch if ch.isprintable() else " " for ch in v)).replace("|", "/").strip()
    return v if len(v) <= n else v[:n - 3].rstrip() + "..."


# ---------------------------------------------------------------- spin -> goal step

def whole(spin, field, low=1, high=2_000_000_000, default=None):
    v = spin.get(field, default)
    if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
        raise Reject(f"{field} must be a whole number from {low} to {high}")
    return v


def words(spin, field, n=60):
    v = spin.get(field)
    if not isinstance(v, str) or not clean(v, n):
        raise Reject(f"{field} must be text")
    return clean(v, n)


def gain_or_target(spin, now, what, high):
    """The number to reach, given as is ("target") or as an amount on top of the last synced value ("gain")."""
    if "gain" not in spin:
        return whole(spin, "target", high=high)
    if now is None:
        raise Reject(f"no {what} known for this character yet: /wl sync first")
    return now + whole(spin, "gain", high=high)


def add_zone(spin, text, check):
    """An optional zone for a counted step."""
    if spin.get("zone") is None:
        return text
    zone = check["zone"] = spin["zone"] if type(spin["zone"]) is int else words(spin, "zone")
    return text + (f" in {zone}" if isinstance(zone, str) else f" on map #{zone}")


def plural(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


def make_step(spin, c):
    """(step, target) for a spin, or Reject. Relative targets are fixed from the last synced snapshot."""
    s = c.get("snapshot") or {}
    kind, target = spin.get("type"), None
    if kind == "level":
        level = s.get("level")
        target = gain_or_target(spin, level, "level", 100)
        if level and target <= level:
            raise Reject(f"already level {level}")
        if s.get("maxLevel") and target > s["maxLevel"]:
            raise Reject(f"level {target} is above the level cap ({s['maxLevel']})")
        text, check = f"Reach level {target}", {"level": target}
    elif kind == "quest":
        target = whole(spin, "questId")
        if target in (s.get("completedQuests") or []):
            raise Reject(f"quest {target} is already turned in")
        text, check = f"Turn in {words(spin, 'name') if spin.get('name') else f'quest #{target}'}", {"quest": target}
    elif kind == "item":
        item, target = whole(spin, "itemId"), whole(spin, "count", default=1)
        text, check = f"Have {target} {words(spin, 'name')}" if spin.get("name") else f"Have {target} of item #{item}", {"item": item, "count": target}
    elif kind == "skill":
        skill = words(spin, "skill")
        rank = next((x.get("rank") for x in s.get("skills") or [] if str(x.get("name")).lower() == skill.lower()), None)
        target = gain_or_target(spin, rank, f"{skill} skill", 1000)
        text, check = f"{skill} to {target}", {"skill": skill, "rank": target}
    elif kind == "rep":
        faction, target = words(spin, "faction"), words(spin, "standing").capitalize()
        if target not in wl.STANDINGS:
            raise Reject("standing must be one of " + ", ".join(wl.STANDINGS))
        text, check = f"{target} with {faction}", {"rep": faction, "standing": target}
    elif kind == "zone":
        target = spin["zone"] if type(spin.get("zone")) is int else words(spin, "zone")
        text, check = f"Go to {target}" if isinstance(target, str) else f"Go to map #{target}", {"zone": target}
    elif kind == "money":
        if "gain" in spin:
            target = gain_or_target(spin, s.get("money"), "money", 2_000_000_000)
            text = f"Earn {wl.coins(spin['gain'])} (hold {wl.coins(target)})"
        else:
            target = whole(spin, "copper")
            text = f"Hold {wl.coins(target)}"
        if (s.get("money") or 0) >= target:
            raise Reject("already has that much gold")
        check = {"money": target}
    elif kind == "kill":
        target = whole(spin, "count", high=10000)
        check = {"kills": target}
        text = add_zone(spin, f"Kill {plural(target, 'creature')}", check)
    elif kind == "quests":
        target = whole(spin, "count", high=1000)
        check = {"quests": target}
        text = add_zone(spin, f"Turn in {plural(target, 'quest')}", check)
    elif kind == "boss":
        target = whole(spin, "count", high=1000, default=1)
        check = {"bosses": target}
        if spin.get("boss") is not None:
            check["boss"] = words(spin, "boss")
            text = f"Defeat {check['boss']}" + (f" {target} times" if target > 1 else "")
        else:
            text = f"Defeat {plural(target, 'dungeon boss', 'dungeon bosses')}"
        text = add_zone(spin, text, check)
    elif kind == "gather":
        target = whole(spin, "count", high=1000)
        check, what = {"gathers": target}, "node"
        if spin.get("node") is not None:
            node = check["node"] = words(spin, "node")
            what = {"mining": "ore vein", "herb": "herb"}.get(node.lower(), node + " node")
        text = add_zone(spin, f"Gather {plural(target, what)}", check)
    elif kind == "manual":
        text, check = words(spin, "text", 90), None
    else:
        raise Reject(f"unknown type {clean(str(kind), 30)!r}")
    step = {"text": "Wheel: " + text}
    label = spin.get("label")
    detail = clean(label, 120) if isinstance(label, str) else ""
    if check is None:
        detail = (detail + ". " if detail else "") + "Click this step when it's done."
    if detail:
        step["detail"] = detail
    if check:
        step["check"] = check
    step["wheel"] = spin["id"]
    return step, target


def current_value(step, c):
    """Where the character stands on a countable step, as of the last sync."""
    s, k = c.get("snapshot") or {}, step.get("check") or {}
    need = wl.counted(k)[1]
    if need:
        return min(wl.step_count(c, {"steps": [step]}, 1), need)
    if "level" in k:
        return s.get("level")
    if "money" in k:
        return s.get("money")
    if "skill" in k:
        return next((x.get("rank") for x in s.get("skills") or []
                     if str(x.get("name")).lower() == k["skill"].lower()), None)
    if "item" in k:
        return sum(int(b.get("n") or 1) for b in s.get("bags") or [] if b.get("id") == k["item"])
    return None


# ---------------------------------------------------------------- the watcher

class Bridge:
    def __init__(self, folder):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.spinlog = self.dir / "spinlog.txt"
        self.results = self.dir / "spinquestresults.txt"
        self.state_file = self.dir / "bridge-state.json"
        self.spins = {}
        if self.state_file.exists():
            self.spins = json.loads(self.state_file.read_text(encoding="utf-8"))
        # A result already reported stands, even if the state file is lost or older: never celebrate twice.
        for r in self.read_lines(self.results):
            if isinstance(r, dict) and r.get("status") in FINAL and r.get("id"):
                self.spins.setdefault(r["id"], {"spin": {"id": r["id"], "character": r.get("character")}})["status"] = r["status"]

    @staticmethod
    def raw_lines(path):
        """Finished lines only: one without its newline is still being written."""
        if not path.exists():
            return []
        text = path.read_bytes().decode("utf-8", errors="replace")
        return [x.strip().lstrip("\ufeff") for x in text.split("\n")[:-1]]

    def read_lines(self, path):
        for line in self.raw_lines(path):
            try:
                yield json.loads(line)
            except ValueError:
                continue

    def save(self):
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.spins, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def report(self, sid, status, **extra):
        e = self.spins[sid]
        line = {"v": 1, "id": sid, "time": now(), "status": status}
        if e["spin"].get("character"):
            line["character"] = e["spin"]["character"]
        line.update(extra)
        with open(self.results, "a", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        if status != "progress":
            e["status"] = status
        self.save()
        print(time.strftime("%H:%M:%S"), status, sid, " ".join(f"{k}={v}" for k, v in extra.items()), flush=True)

    # -------- reading spins

    def take_spins(self):
        for line in self.raw_lines(self.spinlog):
            if not line:
                continue
            try:
                spin = json.loads(line)
            except ValueError:
                spin = None
            sid = spin.get("id") if isinstance(spin, dict) else None
            if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
                bad = "line-" + hashlib.sha1(line.encode("utf-8")).hexdigest()[:12]
                if bad not in self.spins:
                    self.spins[bad] = {"spin": {"id": bad}}
                    self.report(bad, "rejected", reason="not a JSON object with a valid id", line=clean(line, 80))
                continue
            e = self.spins.get(sid)
            if spin.get("type") == "cancel":
                if e and e["status"] not in FINAL:
                    e["cancel"] = True
                elif not e:  # cancelled before we saw the spin
                    self.spins[sid] = {"spin": spin}
                    self.report(sid, "cancelled")
                continue
            if e:
                continue
            name = spin.get("character")
            spin["character"] = clean(name, 60) if isinstance(name, str) else ""
            self.spins[sid] = {"spin": spin, "status": "new"}
        self.save()

    # -------- the goal file

    def goal_now(self, key, c):
        """The goal the player has (file or pasted in game, the newer) and its progress, as {step number: done}."""
        goal, st = wl.char_goals(key, c).get(SLOT, (None, {}))
        if not goal:
            return None, {}
        done = st.get("done") or {}
        if isinstance(done, list):
            done = {i + 1: v for i, v in enumerate(done)}
        done = {int(i): v for i, v in done.items()} if st.get("id") == goal.get("id") else {}
        return goal, done

    @staticmethod
    def find_step(goal, sid, text):
        steps = goal["steps"] if goal else []
        for i, s in enumerate(steps, 1):
            if s.get("wheel") == sid:
                return i
        for i, s in enumerate(steps, 1):  # a coach's rewrite may keep the step but lose the id
            if s.get("text") == text and not s.get("wheel"):
                return i
        return None

    def write_goal(self, key, c, goal, steps, new_id):
        body = {k: goal[k] for k in ("title", "summary", "tips") if goal and goal.get(k)}
        body.setdefault("title", "Legacy Project Wheel")
        body["steps"] = steps
        errs = wl.validate(body)
        if errs:
            raise Reject("the goal couldn't be written: " + "; ".join(errs))
        old = wl.load_goal(key, SLOT)
        if new_id:
            gid = wl.next_goal_id(key, c)
            if old:
                wl.archive_goal(key, SLOT, old)
        else:
            gid = goal["id"]
        wl.save_goal(key, SLOT, gid, wl.ascii_fix(body))
        wl.render_inbox()
        return gid

    def place(self, key, c, e):
        """Make sure the spin's step is on the goal. False when there's no room."""
        sid, step = e["spin"]["id"], e["step"]
        goal, done = self.goal_now(key, c)
        i = self.find_step(goal, sid, wl.ascii_fix(step["text"]))
        if i is None:
            steps = list(goal["steps"]) if goal else []
            open_steps = [s for n, s in enumerate(steps, 1) if not done.get(n)]
            # Adding to the end keeps the goal's id, and so its progress. That isn't safe if the game already
            # has a mark for that step number, and it's no use on a full or finished goal: then the open
            # steps move to a goal with a new id.
            if steps and open_steps and len(steps) < MAX_STEPS and len(steps) + 1 not in done and goal.get("id"):
                gid, i = self.write_goal(key, c, goal, steps + [step], False), len(steps) + 1
            elif len(open_steps) < MAX_STEPS:
                base = goal if open_steps else None
                gid, i = self.write_goal(key, c, base, open_steps + [step], True), len(open_steps) + 1
            else:
                return False
        else:
            gid = goal.get("id")
        # Every goal and step number this spin has held, so a tick is recognized after a coach's rewrite.
        spots = {str(k): v for k, v in (e.get("placed") or {}).items()}
        if spots.get(str(gid)) != i:
            spots[str(gid)] = i
            e["placed"] = spots
            self.save()
        return True

    def remove(self, key, c, e):
        goal, done = self.goal_now(key, c)
        i = self.find_step(goal, e["spin"]["id"], wl.ascii_fix(e["step"]["text"])) if e.get("step") else None
        if i is None:
            return
        rest = [s for n, s in enumerate(goal["steps"], 1) if n != i and not done.get(n)]
        if rest:
            self.write_goal(key, c, goal, rest, True)
            return
        p = wl.goal_path(key, SLOT)
        if p.exists():
            wl.archive_goal(key, SLOT, json.loads(p.read_text(encoding="utf-8")))
            p.unlink()
        wl.render_inbox()

    @staticmethod
    def ticked(c, e):
        st = (c.get("goalStates") or {}).get(SLOT) or {}
        i = (e.get("placed") or {}).get(str(st.get("id")))
        done = st.get("done") or {}
        if i is None:
            return False
        if isinstance(done, list):
            return bool(done[i - 1]) if i <= len(done) else False
        return bool(done.get(str(i)) or done.get(i))

    # -------- one pass

    @staticmethod
    def restore_inbox():
        """An addon update (the CurseForge app's, say) puts back the empty Inbox.lua it ships with. Write the
        goals again."""
        if not wl.goal_files():
            return
        p = wl.inbox_path()
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        if not re.search(r"^WowLink_Inbox = \{\s*[^\s}]", text, re.M):
            wl.render_inbox()
            print(f"{time.strftime('%H:%M:%S')} the addon was updated: goals written to it again", flush=True)

    def step(self):
        self.restore_inbox()
        self.take_spins()
        waiting = [e for e in self.spins.values() if e["status"] not in FINAL]
        if not waiting:
            return
        db, _ = wl.load_db()
        chars = (db or {}).get("chars") or {}
        busy = set()
        # accepted spins first, so a queued one can't take their place
        for e in sorted(waiting, key=lambda e: e["status"] != "accepted"):
            sid, spin = e["spin"]["id"], e["spin"]
            key = next((k for k in chars if k.lower() == spin["character"].lower()), None)
            c = chars.get(key) or {}
            try:
                if key is None and e["status"] != "accepted":
                    if e.get("cancel"):
                        self.report(sid, "cancelled")
                        continue
                    raise Reject(f"no character named {spin['character']!r}: use the full name, and /wl sync on them once")
                if key is None:
                    continue  # accepted earlier; the record will be back
                if e["status"] == "accepted" and self.ticked(c, e):
                    self.report(sid, "complete", **({"target": e["target"]} if e.get("target") is not None else {}))
                    continue
                if e.get("cancel"):
                    self.remove(key, c, e)
                    self.report(sid, "cancelled")
                    continue
                if key in busy:
                    if e["status"] == "new":
                        make_step(spin, c)  # a spin that can't work is turned down now, not when its turn comes
                        self.report(sid, "queued", reason="another spin is active on this character")
                    continue
                if e["status"] != "accepted":
                    # worked out when it becomes active, so "gain" counts from the level then
                    e["step"], e["target"] = make_step(spin, c)
                if not self.place(key, c, e):
                    busy.add(key)
                    if e["status"] == "new":
                        self.report(sid, "queued", reason=f"the goal already has {MAX_STEPS} open steps")
                    continue
                busy.add(key)
                if e["status"] != "accepted":
                    e["seen"] = current_value(e["step"], c)
                    self.report(sid, "accepted", **({"target": e["target"]} if e["target"] is not None else {}))
                    continue
                cur = current_value(e["step"], c)
                if cur is not None and cur != e.get("seen"):
                    e["seen"] = cur
                    self.report(sid, "progress", current=cur, target=e["target"])
            except Reject as r:
                self.report(sid, "rejected", reason=str(r))

    def stamp(self):
        """Changes when there may be something to do."""
        out = []
        for p in (self.spinlog, wl.saved_vars_path(), wl.GOALS, wl.inbox_path()):
            if p and p.exists():
                st = p.stat()
                out.append((str(p), st.st_mtime_ns, st.st_size))
        out += [(p.name, p.stat().st_mtime_ns) for p in sorted(wl.GOALS.glob("*.json"))]
        return out


def lock(folder):
    """Only one bridge per folder, or every spin would be handled twice."""
    fh = open(folder / "bridge.lock", "a+")
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        wl.die(f"a bridge is already running for {folder}")
    return fh


def watch(folder, once):
    held = lock(folder)  # noqa: F841 (kept open for as long as we run)
    b = Bridge(folder)
    if once:
        b.step()
        return
    print(f"Watching {b.spinlog}\nResults go to {b.results}\nCtrl+C stops it.", flush=True)
    last, trouble = None, None
    while True:
        try:
            stamp = b.stamp()
            if stamp != last:
                b.step()
                last, trouble = stamp, None  # our own goal write shows up as one more, harmless pass
        except (Exception, SystemExit) as e:  # a file caught mid-write: try again next time round
            if str(e) != trouble:
                trouble = str(e)
                print(f"{time.strftime('%H:%M:%S')} will retry: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        time.sleep(POLL)


def add_line(folder, obj):
    with open(folder / "spinlog.txt", "a", encoding="utf-8", newline="") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def main(args):
    folder = bridge_dir()
    if "--dir" in args:
        i = args.index("--dir")
        if i + 1 >= len(args):
            wl.die("--dir needs a folder")
        folder, args = Path(args[i + 1]), args[:i] + args[i + 2:]
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return
    folder.mkdir(parents=True, exist_ok=True)
    if not args or args == ["--once"]:
        try:
            watch(folder, bool(args))
        except KeyboardInterrupt:
            print("Stopped.")
    elif args == ["status"]:
        b = Bridge(folder)
        print(f"# {len(b.spins)} spin(s) in {folder}")
        for sid, e in b.spins.items():
            text = (e.get("step") or {}).get("text") or e["spin"].get("label") or ""
            print(f"- {e['status']}: {e['spin'].get('character') or '?'}: {text}  [{sid}]")
    elif args[0] == "spin" and len(args) >= 3:
        spin = {"v": 1, "id": str(uuid.uuid4()), "time": now(), "character": args[1], "type": args[2]}
        for a in args[3:]:
            k, eq, v = a.partition("=")
            if not eq or k in SPIN_KEYS - {"label"}:
                wl.die(f"expected field=value, got {a!r}")
            spin[k] = int(v) if re.fullmatch(r"\d+", v) else v
        add_line(folder, spin)
        print(f"Test spin written: {spin['id']}")
    elif args[0] == "cancel" and len(args) == 2:
        add_line(folder, {"v": 1, "id": args[1], "time": now(), "type": "cancel"})
        print("Cancel written.")
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
