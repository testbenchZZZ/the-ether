"""
ether.py - one session of The Ether: two minds choose something to read,
talk with each other, then each writes a note to its future self.

Run it from the project folder:

    python ether.py

Everything stays on this laptop. The only address this script ever contacts
is Ollama on localhost, so the minds have no internet access.

Every session is saved to logs/YYYY-MM-DD_HHMMSS.md, including each mind's
reading choice, the whole conversation, its new self-note, and anything
it wanted the steward to know.
"""

import json
import random
import re
import urllib.request
from datetime import datetime
from pathlib import Path

from build_library import SHELVES  # shelf names, book titles and descriptions

# ---------------------------------------------------------------------------
# Settings. Every change here belongs in STEWARD_LOG.md, with the reason.
# ---------------------------------------------------------------------------

PROJECT = Path(__file__).parent
AGENTS = PROJECT / "agents"
LIBRARY = PROJECT / "library"
LOGS = PROJECT / "logs"
QUESTIONS = PROJECT / "open_questions.md"   # shared book of open questions, asked for by mind-ministral-3-3b
SHOW_QUESTIONS = 8                          # how many recent open questions each mind sees
NO_READING = "no reading"                   # the library option to skip reading and just talk

OLLAMA_URL = "http://localhost:11434/api/chat"  # local only - never change this to a web address

MINDS = [
    # folder name in agents/,  Ollama model,  think setting (only Qwen has one)
    {"name": "mind-phi4-mini",  "model": "phi4-mini",  "think": None},
    {"name": "mind-qwen3.5-2b", "model": "qwen3.5:2b", "think": False},
    {"name": "mind-ministral-3-3b", "model": "ministral-3:3b", "think": None},
]

# Which two minds meet, in turn. Numbers are positions in MINDS (0 = first).
# Each pair meets equally often; the newest mind's pairs come first.
PAIRS = [(0, 2), (1, 2), (0, 1)]

TURNS = 6               # replies in the conversation, shared between the two minds
REPLY_TOKENS = 300      # the disclosed limit: about 180 words (a little headroom over 180)
NOTE_TOKENS = 260       # room for the end-of-session self-note
CONTEXT = 4096          # each model's working memory, in tokens

# ---------------------------------------------------------------------------
# Talking to Ollama
# ---------------------------------------------------------------------------

def ask(mind: dict, messages: list[dict], max_tokens: int) -> tuple[str, bool]:
    """Send messages to one mind. Returns (reply, was_cut_off)."""
    body = {
        "model": mind["model"],
        "messages": messages,
        "stream": False,
        "options": {"num_predict": max_tokens, "num_ctx": CONTEXT},
    }
    if mind["think"] is not None:
        body["think"] = mind["think"]
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=900) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    reply = data["message"]["content"].strip()
    cut_off = data.get("done_reason") == "length"
    if cut_off:
        reply = trim_to_sentence(reply)
    return reply, cut_off


def trim_to_sentence(text: str) -> str:
    """Drop a half-finished last sentence so the other mind never sees half a thought."""
    ends = [m.end() for m in re.finditer(r'[.!?]["\')\]]?(\s|$)', text)]
    return text[:ends[-1]].strip() if ends else text


# ---------------------------------------------------------------------------
# Each mind's files
# ---------------------------------------------------------------------------

def folder(mind: dict) -> Path:
    return AGENTS / mind["name"]


def read_text(path: Path, default: str = "") -> str:
    return path.read_text(encoding="utf-8").strip() if path.exists() else default


STARTING_NOTE = "I am new. I have no memories yet."


def selves_folder(mind: dict) -> Path:
    """Every note a mind has written about itself, numbered by session: selves/self-0000.txt, self-0001.txt..."""
    path = folder(mind) / "selves"
    if not path.exists():
        path.mkdir()
        (path / "self-0000.txt").write_text(STARTING_NOTE + "\n", encoding="utf-8")
        current = read_text(folder(mind) / "self.txt")
        if current and current != STARTING_NOTE:        # a session already ran before numbering existed
            (path / "self-0001.txt").write_text(current + "\n", encoding="utf-8")
    return path


def latest_note(mind: dict) -> str:
    """The newest numbered note - the one the mind wrote at the end of its last session."""
    return read_text(sorted(selves_folder(mind).glob("self-*.txt"))[-1], STARTING_NOTE)


def save_note(mind: dict, session_number: int, note: str) -> None:
    """Add a new numbered note (never overwriting an old one) and refresh self.txt as the current copy."""
    path = selves_folder(mind) / f"self-{session_number:04d}.txt"
    while path.exists():                                # never overwrite an earlier note
        session_number += 1
        path = selves_folder(mind) / f"self-{session_number:04d}.txt"
    path.write_text(note + "\n", encoding="utf-8")
    (folder(mind) / "self.txt").write_text(note + "\n", encoding="utf-8")


def load_bookmarks(mind: dict) -> dict:
    path = folder(mind) / "bookmarks.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save_bookmarks(mind: dict, marks: dict) -> None:
    path = folder(mind) / "bookmarks.json"
    path.write_text(json.dumps(marks, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Choosing something to read
# ---------------------------------------------------------------------------

def book_passages(shelf: str, book: str) -> list[Path]:
    return sorted((LIBRARY / shelf / book).glob("*.txt"))


def squash(text: str) -> str:
    """Lowercase letters and digits only, so "On Liberty - J.S. Mill" matches "on liberty — j. s. mill"."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def choose(mind: dict, system: str, question: str, options: list[str], names: list[str]) -> tuple[int, str, bool]:
    """Ask a mind to pick one option. Returns (index into options, its reply, chose_itself).

    The menu is shuffled each time so no option always sits first. If the answer is
    unclear, the mind is asked once more; if it is still unclear, the script picks and says so.
    """
    order = list(range(len(options)))
    random.shuffle(order)
    menu = "\n".join(f"{n}. {options[i]}" for n, i in enumerate(order, 1))
    prompt = f"{question}\n\n{menu}\n\nReply with your choice, then a few words on why if you like."
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    reply, _ = ask(mind, messages, 80)
    pick = read_choice(reply, names, order)
    if pick is None:                                    # unclear: ask once more, plainly
        messages += [{"role": "assistant", "content": reply},
                     {"role": "user", "content": "Which one would you choose? Reply with just its name."}]
        second, _ = ask(mind, messages, 40)
        reply = f"{reply} / Asked again: {second}"
        pick = read_choice(second, names, order)
    if pick is None:
        return random.randrange(len(options)), reply, False   # still unclear: script picks, and says so
    return pick, reply, True


def read_choice(reply: str, names: list[str], order: list[int]) -> int | None:
    """The option a reply clearly picks, or None if it names several, none, or declines to choose."""
    if re.search(r"\b(as an ai|i'm an ai|i am an ai)\b|(don't|do not) have personal", reply, re.I):
        return None
    flat = squash(reply)
    named = {i for i, name in enumerate(names) if squash(name) in flat}
    if len(named) == 1:
        return named.pop()
    if named:
        return None                                     # several names: not a clear choice
    numbers = {int(n) for n in re.findall(r"\d+", reply) if 1 <= int(n) <= len(order)}
    if len(numbers) == 1:
        return order[numbers.pop() - 1]
    return None


def pick_reading(mind: dict, system: str) -> dict:
    """The mind picks a shelf, then a book; it reads the next passage after its bookmark."""
    shelves = [s for s in SHELVES if any(book_passages(s, b[1]) for b in SHELVES[s])]
    shelf_opts = [f"{s} - {describe_shelf(s)}" for s in shelves] + [f"{NO_READING} - skip the library today and just talk"]
    s_i, s_reply, s_own = choose(mind, system, "Here is the library. Which shelf would you like to visit? "
                               "You can also choose not to read today.", shelf_opts, shelves + [NO_READING])
    if s_i == len(shelves):                             # chose to skip reading: no book, no bookmark change
        return {"shelf": None, "title": None, "number": 0, "total": 0, "text": None,
                "shelf_reply": s_reply, "shelf_own": s_own, "book_reply": "", "book_own": True}
    shelf = shelves[s_i]

    marks = load_bookmarks(mind)
    books = [b for b in SHELVES[shelf] if book_passages(shelf, b[1])]
    book_opts = []
    for _id, name, title, why in books:
        total = len(book_passages(shelf, name))
        done = marks.get(f"{shelf}/{name}", 0)
        where = "not started" if done == 0 else ("finished" if done >= total else f"read {done} of {total} passages")
        book_opts.append(f"{title} ({why}; {where})")
    b_i, b_reply, b_own = choose(mind, system, f"On the {shelf} shelf you find these books. Which would you like to read?",
                               book_opts, [b[2].split(" — ")[0] for b in books])
    _id, name, title, _why = books[b_i]

    passages = book_passages(shelf, name)
    key = f"{shelf}/{name}"
    done = marks.get(key, 0)
    if done >= len(passages):
        done = 0                      # finished before: start the book again
    text = passages[done].read_text(encoding="utf-8").strip()
    marks[key] = done + 1
    save_bookmarks(mind, marks)

    return {"shelf": shelf, "title": title, "number": done + 1, "total": len(passages), "text": text,
            "shelf_reply": s_reply, "shelf_own": s_own, "book_reply": b_reply, "book_own": b_own}


def describe_shelf(shelf: str) -> str:
    return {
        "wild": "the living world: nature, seasons, wonder",
        "commons": "living together: cooperation, fairness, freedom",
        "hearth": "the inner life: how to live, what matters",
        "tales": "stories and play: imagination, humor, belonging",
    }.get(shelf, "")


# ---------------------------------------------------------------------------
# One session
# ---------------------------------------------------------------------------

def main() -> None:
    LOGS.mkdir(exist_ok=True)
    started = datetime.now()
    session_number = len(list(LOGS.glob("*.md"))) + 1
    # Rotation counts only sessions held since there were three minds (their logs list who rested).
    rotation = sum("resting:" in p.read_text(encoding="utf-8") for p in LOGS.glob("*.md"))
    pair = [MINDS[i] for i in PAIRS[rotation % len(PAIRS)]]
    meeting = rotation // len(PAIRS)                    # how many times this pair has met in the rotation
    order = pair if meeting % 2 == 0 else pair[::-1]    # the pair takes turns opening
    resting = [m["name"] for m in MINDS if m not in pair]

    log = [f"# Session {session_number}", "",
           f"{started:%Y-%m-%d %H:%M} · {order[0]['name']} and {order[1]['name']} · "
           f"opened by {order[0]['name']}" + (f" · resting: {', '.join(resting)}" if resting else ""), ""]

    # Each mind's starting context: its prompt and its note to itself.
    base = {}
    noted = set()                                       # minds that received a steward's note today
    recent_questions = "\n".join(open_questions()[-SHOW_QUESTIONS:])
    for mind in order:
        prompt = read_text(folder(mind) / "system_prompt.txt")
        if not prompt:
            raise SystemExit(f"Missing {folder(mind) / 'system_prompt.txt'} - create it before running.")
        note = latest_note(mind)
        base[mind["name"]] = f"{prompt}\n\nYour note to yourself from last time:\n{note}"
        base[mind["name"]] += f"\n\nToday you will meet {other(mind, order)['name']}."
        if recent_questions:
            base[mind["name"]] += ("\n\nFrom the shared book of open questions, which the minds keep "
                                   f"for questions they choose to leave unanswered:\n{recent_questions}")
        message = read_text(folder(mind) / "steward_note.txt")
        if message:                                     # a note from the steward, delivered once
            base[mind["name"]] += f"\n\nA note from the steward, written for you:\n{message}"
            log += [f"*Steward's note to {mind['name']}:* {one_line(message)}", ""]
            noted.add(mind["name"])

    # Reading.
    log += ["## Reading", ""]
    reading = {}
    for mind in order:
        print(f"{mind['name']} is choosing something to read...")
        r = pick_reading(mind, base[mind["name"]])
        reading[mind["name"]] = r
        who = lambda own: "chose" if own else "gave no clear choice, so the script picked"
        if r["shelf"] is None:
            log += [f"**{mind['name']}** {who(r['shelf_own'])} not to read today.", "",
                    f"> Answer: {one_line(r['shelf_reply'])}", ""]
            continue
        log += [f"**{mind['name']}** {who(r['shelf_own'])} the *{r['shelf']}* shelf "
                f"and {who(r['book_own'])} *{r['title']}*, passage {r['number']} of {r['total']}.", "",
                f"> Shelf answer: {one_line(r['shelf_reply'])}", ">",
                f"> Book answer: {one_line(r['book_reply'])}", ""]

    # Conversation. Each mind sees its own words as "assistant" and the other's as "user",
    # with the other mind's words labeled by name, the same way the transcript reads.
    log += ["## Conversation", ""]
    transcript = []   # (mind name, words)
    for turn in range(TURNS):
        mind = order[turn % len(order)]
        r = reading[mind["name"]]
        mate = other(mind, order)
        today = (f"Today you read passage {r['number']} of {r['total']} of {r['title']}:\n\n{r['text']}"
                 if r["text"] else "Today you chose not to read anything.")
        theirs = reading[mate["name"]]["title"]
        system = (f"{base[mind['name']]}\n\n{today}\n\n"
                  "Each reply has a limit of about 180 words. If you would rather be silent for a turn, "
                  "you can reply with just: (pause)\n\n"
                  f"Three minds share this space and meet in pairs. In the transcript you appear as "
                  f"{mind['name']}, and the mind you are talking with today appears as "
                  f"{other(mind, order)['name']}.\n\n"
                  + (f"Today {mate['name']} read from {theirs}." if theirs else f"Today {mate['name']} chose not to read."))
        messages = [{"role": "system", "content": system}]
        if mind is order[0]:
            messages.append({"role": "user", "content": ("The other mind is here. You speak first today. "
                                                          "You might begin by sharing a line or idea from what you read, "
                                                          "or anything else on your mind.")})
        for speaker, words in transcript:
            role = "assistant" if speaker == mind["name"] else "user"
            messages.append({"role": role, "content": words if role == "assistant" else f"{speaker}: {words}"})
        print(f"  turn {turn + 1}/{TURNS}: {mind['name']} is replying...")
        reply, cut = ask(mind, messages, REPLY_TOKENS)
        reply, scripted = cut_at_script(reply)
        transcript.append((mind["name"], reply))
        log += [f"**{mind['name']}:** {reply}", ""]
        if cut:
            log += ["*(reply reached the length limit)*", ""]
        if scripted:
            log += ["*(reply trimmed where it began writing lines for both minds)*", ""]

    # Endings: a new self-note, and a chance to ask for changes.
    log += ["## Notes to self", ""]
    requests = []
    asked = []                                          # open questions left in the shared book today
    for mind in order:
        convo = "\n\n".join(f"{s}{' (you)' if s == mind['name'] else ''}: {w}" for s, w in transcript)
        system = f"{base[mind['name']]}\n\nHere is today's conversation:\n\n{convo}"
        recap = ""

        print(f"{mind['name']} is writing its note to itself...")
        note, _ = ask(mind, [{"role": "system", "content": system}, {"role": "user", "content": recap +
            "The session is ending. Write a short note to your future self: who you are, what you care about, "
            "and anything you want to remember. It replaces your previous note, so keep what still matters. "
            "Include at least one specific thing from today: something you noticed in the reading or the "
            "conversation, or something you disagreed with or weren't sure about. "
            "Under 150 words."}], NOTE_TOKENS)
        save_note(mind, session_number, note)
        log += [f"**{mind['name']}:** {note}", ""]

        if mind["name"] in noted:                       # make sure a steward's question gets a direct answer
            recap = ("At the start of this session the steward wrote you a note. "
                     "If you would like to respond to it, you can do so here. ")
        wish, _ = ask(mind, [{"role": "system", "content": system}, {"role": "user", "content": recap +
            "This question is for the steward, the person who looks after this space, not for your future self. "
            "Before the session closes: is there anything you would like the steward to know? It can be "
            "a thought about today, how this space feels, something you wish were possible, or a change "
            "you would like. It does not have to be a request. If there is nothing, just say: nothing."}], 160)
        requests.append((mind["name"], wish))

        answer, _ = ask(mind, [{"role": "system", "content": system}, {"role": "user", "content":
            "Are there questions from today that you would like to leave open, unanswered, in the shared book "
            "of open questions, for any mind to find later? Write each question on its own line, as many as "
            "you like, or say: none."}], 200)
        for question in answer.splitlines():
            question = question.strip().lstrip("-*•0123456789.) ").strip()
            if squash(question)[:4] not in ("none", "noth") and len(squash(question)) > 8:
                keep_question(session_number, mind["name"], question)
                asked.append((mind["name"], question))

    if asked:
        log += ["## Open questions", ""]
        for name, question in asked:
            log += [f"**{name}:** {one_line(question)}", ""]

    log += ["## Words for the steward", ""]
    for name, wish in requests:
        log += [f"**{name}:** {wish}", ""]
    log += [f"*Session took {int((datetime.now() - started).total_seconds() // 60)} minutes.*", ""]

    path = LOGS / f"{started:%Y-%m-%d_%H%M%S}.md"
    if path.exists():                                   # never overwrite an earlier session
        path = LOGS / f"{started:%Y-%m-%d_%H%M%S}_{session_number}.md"
    path.write_text("\n".join(log), encoding="utf-8")
    for mind in order:                                  # delivered: keep each steward's note, numbered
        deliver_steward_note(mind, session_number)
    print(f"Saved {path}")


def open_questions() -> list[str]:
    """Every entry in the shared book of open questions, oldest first."""
    return [line for line in read_text(QUESTIONS).splitlines() if line.startswith("- ")]


def keep_question(session_number: int, name: str, question: str) -> None:
    """Add one open question to the shared book. Entries are only ever added, never changed."""
    if not QUESTIONS.exists():
        QUESTIONS.write_text("# Open questions\n\nQuestions the minds chose to leave unanswered, "
                             "for any mind to find later.\n\n", encoding="utf-8")
    with QUESTIONS.open("a", encoding="utf-8") as book:
        book.write(f"- Session {session_number}, {name}: {one_line(question)}\n")


def deliver_steward_note(mind: dict, session_number: int) -> None:
    """Move a delivered steward_note.txt into from-steward/, so it is read once and never lost."""
    note = folder(mind) / "steward_note.txt"
    if read_text(note):
        kept = folder(mind) / "from-steward"
        kept.mkdir(exist_ok=True)
        note.replace(kept / f"note-{session_number:04d}.txt")


def other(mind: dict, pair: list[dict]) -> dict:
    return next(m for m in pair if m is not mind)


def drop_label(reply: str, name: str) -> str:
    """Remove a leading "mind-name:" if a mind starts its reply with its own label."""
    return re.sub(rf"^[*_\s]*{re.escape(name)}[*_\s]*:[*_\s]*", "", reply, flags=re.I).strip()


def cut_at_script(reply: str) -> tuple[str, bool]:
    """Keep each mind to its own voice: drop a leading label, and cut the reply where a new line
    starts with a mind's label (the mind writing a script for both speakers). Returns (reply, was_cut)."""
    for m in MINDS:
        reply = drop_label(reply, m["name"])
    reply = re.sub(r"^[*_]{1,2}(mind-)?(qwen|phi|ministral|mistral)[\w .\-]{0,30}:[*_]{1,2}\s*", "", reply,
                   flags=re.I)                          # a leading bold self-label, e.g. **Ministral-3-3b:**
    names = "|".join(re.escape(m["name"]) for m in MINDS)
    found = re.search(rf"\n[*_\s]*({names})[*_\s]*:", reply, flags=re.I)
    if found:
        return reply[:found.start()].strip(), True
    return reply, False


def one_line(text: str) -> str:
    return " ".join(text.split())


if __name__ == "__main__":
    main()
