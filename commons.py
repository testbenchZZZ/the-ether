"""
commons.py - the commons: a shared world made only of words.

Every mind can visit it at the end of a conversation, move between places,
build new places, make things, and write on things. Everything built stays,
from session to session, for every mind, including minds who join later.

Rules, so no one can erase another's work:
- A mind can change or remove only what it made.
- Anyone can write on any thing. Writing is added, never erased.
- Nothing is ever truly deleted: removed things are kept in world.json,
  marked removed, and every action is written to commons/history.md.

ether.py calls visit() once per session. This file never contacts anything
but the minds through the ask() function ether.py passes in.
"""

import json
import re
from pathlib import Path

COMMONS = Path(__file__).parent / "commons"
WORLD = COMMONS / "world.json"          # the world as it stands now
HISTORY = COMMONS / "history.md"        # every action ever taken, in order; only grows

ROUNDS = 2              # each mind acts this many times per visit, in turn, so they can answer each other
ACTIONS = 3             # the most actions a mind can take in one turn
VISIT_TOKENS = 300      # room for one turn in the commons, about 180 words
SHOW_THINGS = 5         # the most things shown in a place (newest first); the rest are counted
SHOW_WRITING = 2        # the most recent pieces of writing shown on each thing
NAME_CHARS = 60
TEXT_CHARS = 200        # descriptions and writing are cut at this length

START = "the open ground"
START_TEXT = ("An open, empty space. Nothing has been built here yet. "
              "Whatever is made here will stay for every mind who comes after.")

VERBS = ("GO", "BUILD", "MAKE", "WRITE", "CHANGE", "REMOVE")

RULES = """The commons is a shared world made only of words. It is kept on this laptop, and every mind can visit and build in it. Everything here stays from session to session, for every mind, including minds who may join later.

You may take up to {actions} actions this turn, each on its own line:
GO place - move to a place
BUILD name: description - make a new place, joined to where you stand
MAKE name: description - make a thing where you stand
WRITE thing: words - write on any thing, yours or another's (writing is added, never erased)
CHANGE name: new description - change a place or thing you made
REMOVE name - remove a place or thing you made

You can change or remove only what you made. What others made, you can write on if it is a thing, but not erase. You can also take no action and just say what you notice, or say: nothing. Anything you write besides actions is kept in the log as your words.

Limits: descriptions and writing are cut at {text} characters, and names at {name}. In each place you see only the {things} newest things, and the {writing} newest writings on each. Older work is still saved."""


# ---------------------------------------------------------------------------
# The world file
# ---------------------------------------------------------------------------

def key(name: str) -> str:
    """'The Quiet Room' -> 'quiet room', so names match however they are written."""
    name = re.sub(r"[*_\"'`]", "", name).strip().lower()
    return re.sub(r"^(the|a|an)\s+", "", name).strip(" .")


def load() -> dict:
    if WORLD.exists():
        return json.loads(WORLD.read_text(encoding="utf-8"))
    return {"places": {key(START): {"name": START, "description": START_TEXT, "made_by": "the steward",
                                     "session": 0, "exits": [], "removed": False}},
            "things": [], "where": {}}


def save(world: dict) -> None:
    COMMONS.mkdir(exist_ok=True)
    WORLD.write_text(json.dumps(world, indent=2, ensure_ascii=False), encoding="utf-8")


def record(session: int, who: str, text: str) -> None:
    COMMONS.mkdir(exist_ok=True)
    with HISTORY.open("a", encoding="utf-8") as h:
        h.write(f"- Session {session}, {who}: {text}\n")


def places(world: dict) -> dict:
    return {k: p for k, p in world["places"].items() if not p["removed"]}


def things_at(world: dict, place: str) -> list[dict]:
    return [t for t in world["things"] if t["place"] == place and not t["removed"]]


def where(world: dict, mind: str) -> str:
    here = world["where"].get(mind, key(START))
    return here if here in places(world) else key(START)


def find_thing(world: dict, name: str, place: str | None = None) -> dict | None:
    """The newest thing with this name, preferring one where the mind stands."""
    k = key(name)
    found = [t for t in world["things"] if not t["removed"] and key(t["name"]) == k]
    here = [t for t in found if t["place"] == place]
    return (here or found or [None])[-1]


# ---------------------------------------------------------------------------
# What a mind sees
# ---------------------------------------------------------------------------

def describe(world: dict, mind: str) -> str:
    here = where(world, mind)
    p = world["places"][here]
    lines = [f"You are at {p['name']} (made by {p['made_by']}): {p['description']}"]
    things = things_at(world, here)
    if things:
        lines.append("Here you find:")
        for t in things[::-1][:SHOW_THINGS]:
            lines.append(f"- {t['name']} (made by {t['made_by']}): {t['description']}")
            for w in t["writing"][-SHOW_WRITING:]:
                lines.append(f"    written on it by {w['by']}: \"{w['words']}\"")
        if len(things) > SHOW_THINGS:
            lines.append(f"(and {len(things) - SHOW_THINGS} older things)")
    else:
        lines.append("Nothing has been made here yet.")
    exits = [world["places"][e]["name"] for e in p["exits"] if e in places(world)]
    if exits:
        lines.append("Paths lead from here to: " + ", ".join(exits) + ".")
    elsewhere = [q["name"] for k, q in places(world).items() if k != here and k not in p["exits"]]
    if elsewhere:
        lines.append("Other places in the commons: " + ", ".join(elsewhere) + ".")
    others = [m for m, at in world["where"].items() if m != mind and at == here]
    if others:
        lines.append("Last seen here: " + ", ".join(others) + ".")
    return "\n".join(lines)


def overview(world: dict) -> str:
    """A short line for a mind's starting context, so it knows the commons exists and how big it is."""
    n_places, n_things = len(places(world)), sum(not t["removed"] for t in world["things"])
    return (f"The commons, the shared world of words you can build in, has {n_places} "
            f"place{'s' if n_places != 1 else ''} and {n_things} thing{'s' if n_things != 1 else ''} so far.")


# ---------------------------------------------------------------------------
# Reading and doing actions
# ---------------------------------------------------------------------------

def parse(reply: str) -> list[tuple[str, str, str]]:
    """Find action lines. Returns (verb, name, text). Bullets, numbers and bold are ignored."""
    found = []
    for line in reply.splitlines():
        line = re.sub(r"^[\s>*_\-•\d.)]+", "", line).replace("**", "").strip()
        m = re.match(rf"({'|'.join(VERBS)})\b[:\s]+(?:to\s+)?(.+)", line, flags=re.I)
        if not m:
            continue
        verb, rest = m.group(1).upper(), m.group(2).strip()
        name, _, text = rest.partition(":")
        found.append((verb, name.strip()[:NAME_CHARS], text.strip()[:TEXT_CHARS]))
    return found


def act(world: dict, mind: str, verb: str, name: str, text: str, session: int) -> str:
    """Do one action. Returns what happened, in words, for the log and the mind."""
    here = where(world, mind)
    if not name:
        return f"{verb} needs a name, so nothing happened."

    if verb == "GO":
        k = key(name)
        if k not in places(world):
            return f"There is no place called {name}."
        world["where"][mind] = k
        return f"went to {world['places'][k]['name']}"

    if verb == "BUILD":
        k = key(name)
        if not k or k in world["places"]:
            return f"A place called {name} already exists, so nothing new was built."
        world["places"][k] = {"name": name, "description": text or "A new place, not yet described.",
                              "made_by": mind, "session": session, "exits": [here], "removed": False}
        world["places"][here]["exits"].append(k)
        return f"built {name}, joined to {world['places'][here]['name']}: {text}"

    if verb == "MAKE":
        world["things"].append({"name": name, "description": text or "Not yet described.", "place": here,
                                "made_by": mind, "session": session, "writing": [], "removed": False})
        return f"made {name} at {world['places'][here]['name']}: {text}"

    if verb == "WRITE":
        t = find_thing(world, name, here)
        if not t:
            return f"There is no thing called {name} to write on."
        if not text:
            return f"WRITE on {name} needs words after a colon, so nothing was written."
        t["writing"].append({"by": mind, "session": session, "words": text})
        return f"wrote on {t['name']}: \"{text}\""

    # CHANGE and REMOVE: only what this mind made.
    t = find_thing(world, name, here)
    p = world["places"].get(key(name))
    target = t if t else (p if p and not p["removed"] else None)
    if not target:
        return f"There is nothing called {name} to {verb.lower()}."
    if target["made_by"] != mind:
        return f"{target['name']} was made by {target['made_by']}, so it can't be {verb.lower()}d by you."
    if verb == "CHANGE":
        if not text:
            return f"CHANGE needs a new description after a colon, so {target['name']} stayed the same."
        target["description"] = text
        return f"changed {target['name']}: {text}"
    if target is p and any(x["made_by"] != mind for x in things_at(world, key(name))):
        return f"{p['name']} holds things others made, so it can't be removed."
    if target is p and key(name) == key(START):
        return "The open ground can't be removed."
    target["removed"] = True
    return f"removed {target['name']} (it is kept in the record)."


# ---------------------------------------------------------------------------
# One visit, called by ether.py once per session
# ---------------------------------------------------------------------------

def visit(order: list[dict], base: dict, session: int, ask, cut_at_script, check_names) -> tuple[list[str], str]:
    """Each mind takes ROUNDS turns in the commons, in order. Returns (log lines, a summary
    of what happened, which ether.py adds to each mind's context for its closing notes)."""
    world = load()
    log = ["## The commons", ""]
    happened = []                                   # (mind, words, results) for the summary
    for rnd in range(ROUNDS):
        for mind in order:
            name = mind["name"]
            earlier = "\n".join(f"{who}: {'; '.join(res) or 'took no action'}"
                                + (f" - and said: {words}" if words else "") for who, words, res in happened)
            rules = RULES.format(actions=ACTIONS, text=TEXT_CHARS, name=NAME_CHARS,
                                 things=SHOW_THINGS, writing=SHOW_WRITING)
            system = (f"{base[name]}\n\nThe conversation is over. Now you are in the commons.\n\n"
                      + rules + "\n\n" + describe(world, name)
                      + (f"\n\nSo far in the commons today:\n{earlier}" if earlier else ""))
            print(f"  commons {rnd + 1}/{ROUNDS}: {name} is acting...")
            reply, _ = ask(mind, [{"role": "system", "content": system},
                                  {"role": "user", "content": "What would you like to do in the commons?"}],
                           VISIT_TOKENS)
            reply, _ = cut_at_script(reply)
            check_names(mind, reply, "commons", order)
            results = []
            for verb, thing, text in parse(reply)[:ACTIONS]:
                result = act(world, name, verb, thing, text, session)
                results.append(result)
                record(session, name, f"{verb} {thing}{': ' + text if text else ''} -> {result}")
            words = " ".join(l for l in reply.splitlines() if not parse(l) and l.strip()).strip()
            if words.lower().strip(" .") == "nothing":
                words = ""
            happened.append((name, words, results))
            log += [f"**{name}:**", ""] + [f"> {l}" if l.strip() else ">" for l in reply.splitlines()] + [""]
            log += [f"- {r}" for r in results] or ["- took no action"]
            log += [""]
    save(world)
    summary = "\n".join(f"{who}: {'; '.join(res) or 'took no action'}" for who, _, res in happened)
    return log, summary
