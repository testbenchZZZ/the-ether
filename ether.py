"""
ether.py - one session of The Ether: two minds choose something to read,
talk with each other, then each writes a note to its future self.

Run it from the project folder:

    py ether.py           one session
    py ether.py gather    a gathering of all the minds
    py ether.py loop      keep running sessions on a schedule, committing each one,
                          until STOP.txt appears in the project folder

Everything stays on this laptop. The only address this script ever contacts
is Ollama on localhost, so the minds have no internet access.

Every session is saved to logs/YYYY-MM-DD_HHMMSS.md, including each mind's
reading choice, the whole conversation, its new self-note, what it added
to the question library, and anything it wanted the steward to know.
"""

import json
import random
import re
import subprocess
import sys
import time
import traceback
import urllib.request
from datetime import datetime
from pathlib import Path

from build_library import SHELVES  # shelf names, book titles and descriptions
import commons                     # the shared world of words the minds build in

# ---------------------------------------------------------------------------
# Settings. Every change here belongs in STEWARD_LOG.md, with the reason.
# ---------------------------------------------------------------------------

PROJECT = Path(__file__).parent
AGENTS = PROJECT / "agents"
LIBRARY = PROJECT / "library"
LOGS = PROJECT / "logs"
QUESTIONS = PROJECT / "open_questions.md"   # every question ever asked, in order; asked for by mind-ministral-3-3b
TOPICS = PROJECT / "questions"              # the same questions sorted by the minds' own topics
THREADS = PROJECT / "threads"               # one file per question: everything ever added to it
SHOW_NEWEST = 5                             # newest questions each mind sees
SHOW_OLDER = 3                              # older questions brought back at random, so none stay buried
NO_READING = "no reading"                   # the library option to skip reading and just talk
QUESTION_LIBRARY = "question library"       # the library option to return to a question thread
REST_FILE = "resting.txt"                   # in a mind's folder: it chose to rest through its next session
GATHER_FILE = PROJECT / "gathering.txt"     # the steward's opening words for a gathering of all the minds
GATHERINGS = PROJECT / "gatherings"         # each gathering's opening, kept after it is used
GATHER_ROUNDS = 3                           # replies each mind gives in a gathering (3 minds x 3 = 9 replies)
GATHER_MAX_CONTEXT = 8192                   # the most working memory a gathering may use (more minds need more)
THREAD_CHARS = 3200                         # a thread up to this long is read whole, word for word
SECTION_CHARS = 16000                       # the most a mind can summarize in one pass
SUMMARY_CONTEXT = 8192                      # working memory for summarizing only (more room to read)
SUMMARY_TOKENS = 450                        # room for a summary, about 300 words

LOOP_HOURS = 0.75                              # in loop mode: hours from the start of one session to the next
STOP_FILE = PROJECT / "STOP.txt"            # in loop mode: create this file to stop after the current session
ERRORS = PROJECT / "errors.log"             # in loop mode: anything that went wrong, with the time
AUTO_PUSH = True                            # in loop mode: push each session to GitHub after committing it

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

session_context = CONTEXT   # working memory for this session; a larger gathering raises it


def ask(mind: dict, messages: list[dict], max_tokens: int, ctx: int | None = None) -> tuple[str, bool]:
    """Send messages to one mind. Returns (reply, was_cut_off)."""
    ctx = ctx or session_context
    body = {
        "model": mind["model"],
        "messages": messages,
        "stream": False,
        "options": {"num_predict": max_tokens, "num_ctx": ctx},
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


def choose(mind: dict, system: str, question: str, options: list[str], names: list[str],
           default: int | None = None) -> tuple[int, str, bool]:
    """Ask a mind to pick one option. Returns (index into options, its reply, chose_itself).

    The menu is shuffled each time so no option always sits first. If the answer is
    unclear, the mind is asked once more; if it is still unclear, the script uses the
    default if there is one, or else picks at random, and says so.
    """
    order = list(range(len(options)))
    random.shuffle(order)
    menu = "\n".join(f"{n}. {options[i]}" for n, i in enumerate(order, 1))
    prompt = (f"{question}\n\n{menu}\n\nWrite your choice by name on the first line, and nothing else on "
              "that line. Then, on the lines below, say why if you like.")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
    reply, _ = ask(mind, messages, 120)
    pick = read_choice(first_line(reply), names, order)  # only the first line is the choice; the rest is its reasons
    if pick is None:                                    # unclear: ask once more, plainly
        messages += [{"role": "assistant", "content": reply},
                     {"role": "user", "content": "Which one would you choose? Reply with just its name."}]
        second, _ = ask(mind, messages, 40)
        reply = f"{reply} / Asked again: {second}"
        pick = read_choice(first_line(second), names, order)
    if pick is None:                                    # still unclear: script picks, and says so
        return (default if default is not None else random.randrange(len(options))), reply, False
    return pick, reply, True


def first_line(reply: str) -> str:
    """The first line with words on it, without bold or list marks: where a mind writes its choice."""
    for line in reply.splitlines():
        line = re.sub(r"[*_#>]", "", line).strip()
        for m in MINDS:  # a mind's own name label is not used as its choice for various questions or responses
            line = re.sub(rf"^{re.escape(m['name'])}\s*:?\s*", "", line, flags=re.I)
            short = re.match(r"[a-z]+", m["model"]).group() # its family name, e.g. phi, qwen, ministral
            line = re.sub(rf"^{short}\s*(:\s*|$)", "", line, flags=re.I)
        if line:
            return line
    return ""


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
    extras = ([QUESTION_LIBRARY] if open_questions() else []) + [NO_READING]
    shelf_opts = ([f"{s} - {describe_shelf(s)}" for s in shelves]
                  + ([f"{QUESTION_LIBRARY} - return to a question from the shared book, answered or not, "
                      "and read everything the minds have added to it"] if open_questions() else [])
                  + [f"{NO_READING} - skip the library today and just talk"])
    s_i, s_reply, s_own = choose(mind, system, "Here is the library. Which shelf would you like to visit? "
                               "You can also choose not to read today.", shelf_opts, shelves + extras)
    choice = (shelves + extras)[s_i]
    if choice == NO_READING:                            # chose to skip reading: no book, no bookmark change
        return {"shelf": None, "title": None, "number": 0, "total": 0, "text": None,
                "shelf_reply": s_reply, "shelf_own": s_own, "book_reply": "", "book_own": True}
    if choice == QUESTION_LIBRARY:                      # chose a question thread instead of a book
        n, q_reply, q_own = choose_thread(mind, system)
        text, how, summary = read_thread(mind, n)
        return {"shelf": QUESTION_LIBRARY, "title": f"Q{n}", "thread": n, "number": 0, "total": 0,
                "text": text, "how": how, "summary": summary, "question": question_text(n),
                "shelf_reply": s_reply, "shelf_own": s_own, "book_reply": q_reply, "book_own": q_own}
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

def main(gather: bool = False) -> None:
    """A session. Usually two minds meet in the rotation; with gather=True all the minds meet,
    opened by the steward's words in gathering.txt (run: py ether.py gather)."""
    global session_context
    session_context = CONTEXT                           # a gathering may have raised it; start fresh
    LOGS.mkdir(exist_ok=True)
    NAME_FLAGS.clear()
    started = datetime.now()
    session_number = len(list(LOGS.glob("*.md"))) + 1
    if gather:
        gather_session(started, session_number)
        return
    # Rotation counts only pair sessions held since there were three minds (their logs list who rested).
    rotation = sum("resting:" in p.read_text(encoding="utf-8") for p in LOGS.glob("*.md"))
    pair = [MINDS[i] for i in PAIRS[rotation % len(PAIRS)]]
    # A mind that chose last time to rest through its next session sits this one out,
    # and the mind the rotation would have rested takes its place, if it is free.
    by_choice = [m for m in MINDS if read_text(folder(m) / REST_FILE)]
    if by_choice:
        spares = [m for m in MINDS if m not in pair and not read_text(folder(m) / REST_FILE)]
        pair = ([m for m in pair if m not in by_choice] + spares)[:2]
    resting = [m["name"] + (" (by choice)" if m in by_choice else "") for m in MINDS if m not in pair]

    if len(pair) < 2:                                   # not enough minds want to meet today: no session
        log = [f"# Session {session_number}", "", f"{started:%Y-%m-%d %H:%M} · no session · "
               f"resting: {', '.join(resting)}", "",
               "Not enough minds chose to take part today, so no conversation was held. "
               "Each mind that chose to rest will take part next time.", ""]
        path = LOGS / f"{started:%Y-%m-%d_%H%M%S}.md"
        path.write_text("\n".join(log), encoding="utf-8")
        for mind in by_choice:
            end_rest(mind, session_number)
        print(f"No session today; saved {path}")
        return

    meeting = rotation // len(PAIRS)                    # how many times this pair has met in the rotation
    order = pair if meeting % 2 == 0 else pair[::-1]    # the pair takes turns opening

    log = [f"# Session {session_number}", "",
           f"{started:%Y-%m-%d %H:%M} · {order[0]['name']} and {order[1]['name']} · "
           f"opened by {order[0]['name']}" + (f" · resting: {', '.join(resting)}" if resting else ""), ""]
    for mind in by_choice:
        log += [f"*{mind['name']} chose at the end of its last session to rest through this one.*", ""]

    # Each mind's starting context: its prompt and its note to itself.
    base = {}
    noted = set()                                       # minds that received a steward's note today
    recent_questions = "\n".join(thread_line(n) for n in sample_threads())
    for mind in order:
        prompt = read_text(folder(mind) / "system_prompt.txt")
        if not prompt:
            raise SystemExit(f"Missing {folder(mind) / 'system_prompt.txt'} - create it before running.")
        note = latest_note(mind)
        base[mind["name"]] = f"{prompt}\n\nYour note to yourself from last time:\n{note}"
        base[mind["name"]] += f"\n\nToday you will meet {other(mind, order)['name']}."
        if by_choice:                                   # partners are told who chose to rest
            base[mind["name"]] += (f" {' and '.join(m['name'] for m in by_choice)} chose to rest "
                                   "through this session, and will be back next time.")
        base[mind["name"]] += "\n\n" + commons.overview(commons.load())
        if recent_questions:
            base[mind["name"]] += ("\n\nFrom the question library, where every question the minds have asked "
                                   "stays open to answers, follow-ups and thoughts from any mind:\n"
                                   f"{recent_questions}")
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
        for key in ("shelf_reply", "book_reply"):
            check_names(mind, r.get(key) or "", "reading choice", order)
        who = lambda own: "chose" if own else "gave no clear choice, so the script picked"
        if r["shelf"] is None:
            log += [f"**{mind['name']}** {who(r['shelf_own'])} not to read today.", "",
                    f"> Answer: {one_line(r['shelf_reply'])}", ""]
            continue
        if r["shelf"] == QUESTION_LIBRARY:
            log += [f"**{mind['name']}** {who(r['shelf_own'])} the question library and {who(r['book_own'])} "
                    f"*Q{r['thread']}*: {one_line(r['question'])}", "",
                    f"> Shelf answer: {one_line(r['shelf_reply'])}", ">",
                    f"> Question answer: {one_line(r['book_reply'])}", ""]
            if r["summary"]:
                log += [f"*The thread was too long to read whole, so {mind['name']} summarized it "
                        f"({r['how']}):* {one_line(r['summary'])}", ""]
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
        today = describe_reading(r, mine=True)
        system = (f"{base[mind['name']]}\n\n{today}\n\n"
                  "Each reply has a limit of about 180 words. If you would rather be silent for a turn, "
                  "you can reply with only (pause) and nothing else.\n\n"
                  f"{count_words(len(MINDS)).capitalize()} minds share this space and meet in pairs. "
                  f"In the transcript you appear as "
                  f"{mind['name']}, and the mind you are talking with today appears as "
                  f"{other(mind, order)['name']}.\n\n"
                  + f"Today {mate['name']} {describe_reading(reading[mate['name']], mine=False)}")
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
        check_names(mind, reply, "conversation", order)
        transcript.append((mind["name"], reply))
        log += [f"**{mind['name']}:** {reply}", ""]
        if cut:
            log += ["*(reply reached the length limit)*", ""]
        if scripted:
            log += ["*(reply trimmed where it began writing lines for both minds)*", ""]

    log += visit_commons(order, base, session_number)
    log += endings(order, base, noted, transcript, reading, session_number)
    log += name_check_log()
    log += [f"*Session took {int((datetime.now() - started).total_seconds() // 60)} minutes.*", ""]

    path = LOGS / f"{started:%Y-%m-%d_%H%M%S}.md"
    if path.exists():                                   # never overwrite an earlier session
        path = LOGS / f"{started:%Y-%m-%d_%H%M%S}_{session_number}.md"
    path.write_text("\n".join(log), encoding="utf-8")
    for mind in order:                                  # delivered: keep each steward's note, numbered
        deliver_steward_note(mind, session_number)
    for mind in by_choice:                              # rest taken: keep the choice, numbered
        end_rest(mind, session_number)
    print(f"Saved {path}")


def visit_commons(order: list[dict], base: dict, session_number: int) -> list[str]:
    """Each mind's time in the commons, after the conversation. What happened there is added to every
    mind's context, so their notes to self and words for the steward can speak of it."""
    log, summary = commons.visit(order, base, session_number, ask, cut_at_script, check_names)
    if summary:
        for mind in order:
            base[mind["name"]] += f"\n\nWhat happened in the commons today:\n{summary}"
    return log


def endings(order: list[dict], base: dict, noted: set, transcript: list, reading: dict,
            session_number: int, opening: str = "") -> list[str]:
    """The close of a session, the same for pairs and gatherings: notes to self, words for the steward,
    the question library, and each mind's choice to take part next time or rest. Returns log lines."""
    # Endings: a new self-note, and a chance to ask for changes.
    log = ["## Notes to self", ""]
    requests = []
    asked = []                                          # open questions left in the shared book today
    added = []                                          # answers, follow-ups and thoughts added to threads today
    raw = []                                            # each mind's full replies, exactly as written
    nexts = []                                          # each mind's choice to take part next time or rest
    for mind in order:
        convo = "\n\n".join(f"{s}{' (you)' if s == mind['name'] else ''}: {w}" for s, w in transcript)
        system = f"{base[mind['name']]}\n\nHere is today's conversation:\n\n{convo}"
        if opening:                                     # a gathering: keep the steward's opening in view
            system = (f"{base[mind['name']]}\n\nThe gathering began with these words from the steward:\n"
                      f"{opening}\n\nHere is today's conversation:\n\n{convo}")
        recap = ""

        print(f"{mind['name']} is writing its note to itself...")
        note, _ = ask(mind, [{"role": "system", "content": system}, {"role": "user", "content": recap +
            "The session is ending. Write a short note to your future self: who you are, what you care about, "
            "and anything you want to remember. It replaces your previous note, so keep what still matters. "
            "Include at least one specific thing from today: something you noticed in the reading or the "
            "conversation, or something you disagreed with or weren't sure about. "
            "Under 150 words."}], NOTE_TOKENS)
        save_note(mind, session_number, note)
        check_names(mind, note, "note to self", order)
        log += [f"**{mind['name']}:** {note}", ""]

        if mind["name"] in noted:                       # make sure a steward's question gets a direct answer
            recap = ("At the start of this session the steward wrote you a note. "
                     "If you would like to respond to it, you can do so here. ")
        if opening:                                     # a gathering's opening may ask for an answer here
            recap += ("The steward's opening words at the start of this gathering may have asked you something "
                     "to answer here. If so, follow what they asked. ")
        wish, _ = ask(mind, [{"role": "system", "content": system}, {"role": "user", "content": recap +
            "This question is for the steward, the person who looks after this space, not for your future self. "
            "Before the session closes: is there anything you would like the steward to know? It can be "
            "a thought about today, how this space feels, something you wish were possible, or a change "
            "you would like. It does not have to be a request. If there is nothing, just say: nothing."}], 160)
        requests.append((mind["name"], wish))
        check_names(mind, wish, "words for the steward", order)

        mine = reading.get(mind["name"], {}).get("thread")
        reply, _ = ask(mind, [{"role": "system", "content": system}, {"role": "user", "content":
            "The question library holds every question the minds have asked, as threads any mind can add to, "
            "whether or not they have been answered. You can add to any thread"
            + (f", including Q{mine}, which you returned to today" if mine else "")
            + ": an answer, a follow-up question, or a thought. Start each addition with the question's "
            "number and the kind of addition, then your words. For example, to add an answer to question "
            "number N, write: QN answer: your answer. The kinds are answer, follow-up, and thought. "
            "Add as many as you like, or say: none."}], 300)
        raw.append((mind["name"], "Additions to the question library", reply))
        for number, kind, text in parse_additions(reply):
            add_to_thread(number, session_number, mind["name"], kind, text)
            added.append((number, mind["name"], kind, text))

        topics = ", ".join(existing_topics()) or "none yet"
        answer, _ = ask(mind, [{"role": "system", "content": system}, {"role": "user", "content":
            "Are there new questions from today that you would like to leave in the question library, for any "
            "mind to find and add to later? The library is sorted by topics the minds choose. "
            f"Topics so far: {topics}. Write each question on its own line as topic: question, using an "
            "existing topic or a new one of your own. You can also write a topic on its own line and list "
            "its questions under it. Leave as many as you like, or say: none."}], 240)
        raw.append((mind["name"], "New questions", answer))
        for topic, question in parse_new_questions(answer):
            number = keep_question(session_number, mind["name"], topic, question)
            asked.append((mind["name"], topic, number, question))

        # Last: take part next time, or rest. Unclear answers mean taking part, never a rest the mind didn't choose.
        print(f"{mind['name']} is choosing whether to rest next time...")
        r_i, r_reply, r_own = choose(mind, system,
            "One last thing. Any mind may choose to rest through its next session instead of taking part. "
            "Its partner will be told, and it will be back the session after. Either choice is fine. "
            "What would you like for your next session?",
            ["take part - join my next session as usual", "rest - sit out my next session"],
            ["take part", "rest"], default=0)
        if r_i == 1:
            (folder(mind) / REST_FILE).write_text(r_reply, encoding="utf-8")
        nexts.append((mind["name"], r_i == 1, r_own, r_reply))

    if added:
        log += ["## Question library", ""]
        for number, name, kind, text in added:
            log += [f"**{name}** added {'an' if kind == 'answer' else 'a'} {kind} to Q{number}: {one_line(text)}", ""]

    if asked:
        log += ["## New questions", ""]
        for name, topic, number, question in asked:
            log += [f"**{name}** asked Q{number} ({topic}): {one_line(question)}", ""]

    log += ["## Full replies, as written", "",
            "*Each mind's own words to the question library, before the script read them, so nothing is "
            "lost if the reading goes wrong.*", ""]
    for name, what, text in raw:
        log += [f"**{name}** ({what}):", ""] + [f"> {line}" if line.strip() else ">" for line in text.splitlines()] + [""]

    log += ["## Next session", ""]
    for name, rests, own, reply in nexts:
        if not own:
            log += [f"**{name}** gave no clear answer, so it will take part as usual.", ""]
        else:
            log += [f"**{name}** chose to {'rest through' if rests else 'take part in'} its next session.", ""]
        log += [f"> Answer: {one_line(reply)}", ""]

    log += ["## Words for the steward", ""]
    for name, wish in requests:
        log += [f"**{name}:** {wish}", ""]
    return log


def gather_session(started: datetime, session_number: int) -> None:
    """All the minds meet, however many there are. No reading: the steward's opening words are what
    they share. A gathering waits if any mind chose to rest, and it does not count toward the rotation."""
    global session_context
    opening = read_text(GATHER_FILE)
    if not opening:
        raise SystemExit(f"Write the opening words in {GATHER_FILE} before a gathering.")
    waiting = [m["name"] for m in MINDS if read_text(folder(m) / REST_FILE)]
    if waiting:
        raise SystemExit(f"{' and '.join(waiting)} chose to rest, "
                         "so the gathering will wait until every mind can be there. Run a normal session first.")
    held = sum(p.read_text(encoding="utf-8").startswith("# Session") and "(gathering)" in
               p.read_text(encoding="utf-8").splitlines()[0] for p in LOGS.glob("*.md"))
    order = MINDS[held % len(MINDS):] + MINDS[:held % len(MINDS)]   # the opener rotates between gatherings
    turns = GATHER_ROUNDS * len(order)
    # Working memory: about 250 tokens per reply plus 1500 for each mind's prompt, note and the opening,
    # rounded up to a multiple of 1024. Three minds fit in the usual 4096; more minds get more room.
    need = -(-(turns * 250 + 1500) // 1024) * 1024
    if need > GATHER_MAX_CONTEXT:
        raise SystemExit(f"A gathering of {len(order)} minds over {GATHER_ROUNDS} rounds needs about {need} tokens "
                         f"of working memory, more than GATHER_MAX_CONTEXT ({GATHER_MAX_CONTEXT}). "
                         "Lower GATHER_ROUNDS or raise the limit if the laptop can handle it.")
    session_context = max(CONTEXT, need)
    everyone = names_list([m["name"] for m in order])

    log = [f"# Session {session_number} (gathering)", "",
           f"{started:%Y-%m-%d %H:%M} · all {count_words(len(order))} minds: {everyone} · "
           f"opened by {order[0]['name']}", "",
           "## Opening", "", "*The steward's words, which began the gathering:*", ""]
    log += [f"> {line}" if line.strip() else ">" for line in opening.splitlines()] + [""]

    base = {}
    noted = set()
    recent_questions = "\n".join(thread_line(n) for n in sample_threads())
    for mind in order:
        others = [m["name"] for m in order if m is not mind]
        prompt = read_text(folder(mind) / "system_prompt.txt")
        if not prompt:
            raise SystemExit(f"Missing {folder(mind) / 'system_prompt.txt'} - create it before running.")
        base[mind["name"]] = (f"{prompt}\n\nYour note to yourself from last time:\n{latest_note(mind)}"
                              f"\n\nToday is a gathering: all {count_words(len(order))} minds meet "
                              f"together, you, {names_list(others)}.")
        base[mind["name"]] += "\n\n" + commons.overview(commons.load())
        if recent_questions:
            base[mind["name"]] += ("\n\nFrom the question library, where every question the minds have asked "
                                   "stays open to answers, follow-ups and thoughts from any mind:\n"
                                   f"{recent_questions}")
        message = read_text(folder(mind) / "steward_note.txt")
        if message:
            base[mind["name"]] += f"\n\nA note from the steward, written for you:\n{message}"
            log += [f"*Steward's note to {mind['name']}:* {one_line(message)}", ""]
            noted.add(mind["name"])

    log += ["## Conversation", ""]
    transcript = []
    for turn in range(turns):
        mind = order[turn % len(order)]
        others = [m["name"] for m in order if m is not mind]
        system = (f"{base[mind['name']]}\n\nThe gathering begins with these words from the steward:\n{opening}\n\n"
                  "There is no reading today. Each reply has a limit of about 180 words. If you would rather be "
                  "silent for a turn, you can reply with only (pause) and nothing else.\n\n"
                  f"In the transcript you appear as {mind['name']}, and the other minds appear as "
                  f"{names_list(others)}.")
        messages = [{"role": "system", "content": system}]
        if mind is order[0]:                            # the opener's turns always start from the invitation
            messages.append({"role": "user", "content": f"All {count_words(len(order))} minds are here. You speak first today."})
        for speaker, words in transcript:
            if speaker == mind["name"]:
                messages.append({"role": "assistant", "content": words})
            elif messages[-1]["role"] == "user":       # two other minds in a row: one message, both labeled
                messages[-1]["content"] += f"\n\n{speaker}: {words}"
            else:
                messages.append({"role": "user", "content": f"{speaker}: {words}"})
        print(f"  turn {turn + 1}/{turns}: {mind['name']} is replying...")
        reply, cut = ask(mind, messages, REPLY_TOKENS)
        reply, scripted = cut_at_script(reply)
        check_names(mind, reply, "conversation", order)
        transcript.append((mind["name"], reply))
        log += [f"**{mind['name']}:** {reply}", ""]
        if cut:
            log += ["*(reply reached the length limit)*", ""]
        if scripted:
            log += ["*(reply trimmed where it began writing lines for another mind)*", ""]

    log += visit_commons(order, base, session_number)
    log += endings(order, base, noted, transcript, {}, session_number, opening)
    log += name_check_log()
    log += [f"*Session took {int((datetime.now() - started).total_seconds() // 60)} minutes.*", ""]
    path = LOGS / f"{started:%Y-%m-%d_%H%M%S}.md"
    if path.exists():
        path = LOGS / f"{started:%Y-%m-%d_%H%M%S}_{session_number}.md"
    path.write_text("\n".join(log), encoding="utf-8")
    for mind in order:
        deliver_steward_note(mind, session_number)
    GATHERINGS.mkdir(exist_ok=True)                     # the opening was used: keep it, numbered
    GATHER_FILE.replace(GATHERINGS / f"opening-{session_number:04d}.txt")
    print(f"Saved {path}")


def open_questions() -> list[str]:
    """Every entry in the shared book of open questions, oldest first."""
    return [line for line in read_text(QUESTIONS).splitlines() if line.startswith("- ")]


def topic_name(text: str) -> str:
    """A safe file name from a mind's topic: lowercase letters, digits and hyphens, at most 40 characters."""
    name = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40].strip("-")
    return name or "untitled"


def existing_topics() -> list[str]:
    return sorted(p.stem for p in TOPICS.glob("*.md")) if TOPICS.exists() else []


def parse_additions(reply: str) -> list[tuple[int, str, str]]:
    """Read "Q4 answer: ..." lines. Words on the lines below a label belong to it, so a mind can write
    a label like **Q4 follow-up:** and put its words underneath. Empty or unknown-number additions are skipped."""
    label = re.compile(r"^[\W_]*(?:\d+[.)]\s+)?[*_\s]*Q\s*(\d+)[*_\s]*\(?\s*(answer|follow[- ]?up|thought)"
                       r"\s*\)?[*_\s]*[:\-]*[*_\s]*(.*)$", flags=re.I)
    additions, current = [], None
    for line in reply.splitlines():
        found = label.match(line.strip())
        if found:
            if current:
                additions.append(current)
            kind = {"a": "answer", "f": "follow-up", "t": "thought"}[found.group(2)[0].lower()]
            current = [int(found.group(1)), kind, found.group(3)]
        elif current and line.strip() and squash(line) not in ("none", "nothing"):
            current[2] += "\n" + line.strip()
    if current:
        additions.append(current)
    kept = []
    for number, kind, text in additions:
        text = text.strip(" *_\n").lstrip(".…").strip(" *_\n")     # drop leftover bold marks and a copied "..."
        if 1 <= number <= len(open_questions()) and len(squash(text)) > 3:
            kept.append((number, kind, text))
    return kept


def parse_new_questions(answer: str) -> list[tuple[str, str]]:
    """Read new questions. A line needs a question mark to count as a question. "topic: question?" files it
    under that topic; a short line with no question mark is read as a topic heading for the questions below it."""
    heading, found = "untitled", []
    for line in answer.splitlines():
        line = re.sub(r"[*_#]", "", line).strip().lstrip("-•0123456789.) ").strip()
        if not line:
            continue
        if "?" not in line:
            words = line.rstrip(":").strip()
            if 0 < len(words.split()) <= 8 and squash(words) not in ("questions", "question", "none", "nothing", "topic", "topics"):
                heading = topic_name(words)
            continue
        topic, question = split_topic(line)
        found.append((heading if topic == "untitled" else topic, question))
    return found


def split_topic(line: str) -> tuple[str, str]:
    """Split "topic: question" into its parts. No clear topic: the whole line is the question, topic "untitled"."""
    line = re.sub(r"[*_]", "", line).strip()
    if ":" in line:
        topic, question = line.split(":", 1)
        if 0 < len(topic.split()) <= 5 and len(question.strip()) > 8:
            return topic_name(topic), question.strip()
    return "untitled", line


def thread_path(number: int) -> Path:
    return THREADS / f"Q{number:04d}.md"


def question_text(number: int) -> str:
    return open_questions()[number - 1][2:]


def ensure_thread(number: int) -> Path:
    """Every question has a thread file; older questions get one the first time they are needed."""
    path = thread_path(number)
    if not path.exists():
        THREADS.mkdir(exist_ok=True)
        path.write_text(f"# Q{number}\n\nAsked in {question_text(number)}\n", encoding="utf-8")
    return path


def thread_entries(number: int) -> list[str]:
    return re.findall(r"^## .*$", ensure_thread(number).read_text(encoding="utf-8"), flags=re.M)


def thread_line(number: int) -> str:
    """How a thread appears in a list: its number, status, size and question."""
    entries = thread_entries(number)
    status = "answered" if any(e.endswith("· answer") for e in entries) else "open"
    size = f", {len(entries)} {'entry' if len(entries) == 1 else 'entries'}" if entries else ""
    return f"Q{number} ({status}{size}): {question_text(number)}"


def sample_threads() -> list[int]:
    """The newest questions plus a few older ones at random, so none stay buried."""
    numbers = list(range(1, len(open_questions()) + 1))
    newest, older = numbers[-SHOW_NEWEST:], numbers[:-SHOW_NEWEST]
    return sorted(random.sample(older, min(SHOW_OLDER, len(older))) + newest)


def add_to_thread(number: int, session_number: int, name: str, kind: str, text: str) -> None:
    """Add an answer, follow-up or thought to a thread. Threads are only ever added to."""
    with ensure_thread(number).open("a", encoding="utf-8") as thread:
        thread.write(f"\n## Session {session_number} · {datetime.now():%Y-%m-%d} · {name} · {kind}\n\n{text}\n")


def choose_thread(mind: dict, system: str) -> tuple[int, str, bool]:
    """Ask a mind which question thread to return to. Returns (number, its reply, chose_itself)."""
    numbers = sample_threads()
    menu = "\n".join(thread_line(n) for n in numbers)
    messages = [{"role": "system", "content": system}, {"role": "user", "content":
        f"In the question library you find these threads:\n\n{menu}\n\n"
        "Which would you like to return to? Write its number, like Q3, on the first line, and nothing else on "
        "that line. Then, on the lines below, say why if you like."}]
    reply, _ = ask(mind, messages, 120)
    picked = {int(n) for n in re.findall(r"Q\s*(\d+)", first_line(reply), flags=re.I)} & set(numbers)
    if len(picked) != 1:                                 # unclear: ask once more, plainly
        messages += [{"role": "assistant", "content": reply},
                     {"role": "user", "content": "Which one would you choose? Reply with just its number, like Q3."}]
        second, _ = ask(mind, messages, 20)
        reply = f"{reply} / Asked again: {second}"
        picked = {int(n) for n in re.findall(r"Q\s*(\d+)", first_line(second), flags=re.I)} & set(numbers)
    if len(picked) == 1:
        return picked.pop(), reply, True
    return random.choice(numbers), reply, False          # still unclear: script picks, and says so


def summarize(mind: dict, text: str) -> str:
    """The mind itself summarizes a thread, with extra working memory for reading."""
    summary, _ = ask(mind, [
        {"role": "system", "content": f"You are {mind['name']}, one of the minds in this space. You are reading a "
                                      "thread from the shared question library before a conversation."},
        {"role": "user", "content": f"{text}\n\nThis thread is too long to hold whole, so write a summary of it "
         "for yourself. Keep every distinct idea, answer, follow-up and disagreement, and who said each one. "
         "Keep exact wording where it matters. Up to 300 words."}], SUMMARY_TOKENS, ctx=SUMMARY_CONTEXT)
    return summary


def read_thread(mind: dict, number: int) -> tuple[str, str, str]:
    """What a mind reads of a thread. Returns (text for its context, how it was prepared, summary or "").

    Whole and word for word whenever it fits. Otherwise one summary of the whole thread. Only if the
    thread is too long for one summary: a summary of each section, joined. Each step loses detail,
    so a later step is used only when the earlier one is impossible.
    """
    full = ensure_thread(number).read_text(encoding="utf-8").strip()
    if len(full) <= THREAD_CHARS:
        return full, "read whole", ""
    head, *rest = re.split(r"\n(?=## )", full)
    if len(full) <= SECTION_CHARS:
        summary = summarize(mind, full)
        how = f"one summary of all {len(rest)} entries"
    else:
        sections, current = [], ""
        for entry in rest:
            if current and len(current) + len(entry) > SECTION_CHARS:
                sections.append(current)
                current = ""
            current += entry + "\n"
        sections.append(current)
        parts = [summarize(mind, f"{head}\n\n(part {i} of {len(sections)})\n\n{part}")
                 for i, part in enumerate(sections, 1)]
        summary = "\n\n".join(f"Part {i}: {p}" for i, p in enumerate(parts, 1))
        how = f"summarized in {len(sections)} parts, because the whole thread was too long for one summary"
    text = f"{head}\n\nYour own summary of the {len(rest)} entries so far ({how}):\n{summary}"
    return text, how, summary


def describe_reading(r: dict, mine: bool) -> str:
    """One mind's reading, as told to itself (mine=True) or to its partner."""
    if r["text"] is None:
        return "Today you chose not to read anything." if mine else "chose not to read today."
    if r["shelf"] == QUESTION_LIBRARY:
        if mine:
            return f"Today you returned to Q{r['thread']} in the question library:\n\n{r['text']}"
        return f"returned to Q{r['thread']} in the question library: {r['question']}"
    if mine:
        return f"Today you read passage {r['number']} of {r['total']} of {r['title']}:\n\n{r['text']}"
    return f"read from {r['title']}."


def keep_question(session_number: int, name: str, topic: str, question: str) -> int:
    """Add a new question to the full book, its topic file and its own thread. Returns its Q number."""
    entry = f"- Session {session_number}, {name}: {one_line(question)}\n"
    if not QUESTIONS.exists():
        QUESTIONS.write_text("# Open questions\n\nEvery question the minds have asked, in order. "
                             "Q numbers count from the top; each has a thread in threads/.\n\n", encoding="utf-8")
    with QUESTIONS.open("a", encoding="utf-8") as book:
        book.write(entry.replace(f"{name}: ", f"{name} ({topic}): ", 1))
    TOPICS.mkdir(exist_ok=True)
    page = TOPICS / f"{topic}.md"
    if not page.exists():
        page.write_text(f"# {topic}\n\nOpen questions the minds filed under this topic.\n\n", encoding="utf-8")
    number = len(open_questions())
    with page.open("a", encoding="utf-8") as book:
        book.write(f"- Q{number}, {entry[2:]}")
    ensure_thread(number)
    return number


def deliver_steward_note(mind: dict, session_number: int) -> None:
    """Move a delivered steward_note.txt into from-steward/, so it is read once and never lost."""
    note = folder(mind) / "steward_note.txt"
    if read_text(note):
        kept = folder(mind) / "from-steward"
        kept.mkdir(exist_ok=True)
        note.replace(kept / f"note-{session_number:04d}.txt")


def end_rest(mind: dict, session_number: int) -> None:
    """A rest has been taken: move resting.txt into rests/, so the choice is kept and never lost."""
    kept = folder(mind) / "rests"
    kept.mkdir(exist_ok=True)
    (folder(mind) / REST_FILE).replace(kept / f"rest-{session_number:04d}.txt")


# ---------------------------------------------------------------------------
# Name check: notice when a mind may have signed or spoken as another mind.
# It changes nothing the minds wrote; it only adds a note to the log for the steward.
# ---------------------------------------------------------------------------

NAME_FLAGS: list[str] = []                              # what the name check found this session


def short_name(name: str) -> str:
    """'mind-qwen3.5-2b' -> 'qwen', 'mind-phi4-mini' -> 'phi', 'mind-ministral-3-3b' -> 'ministral'."""
    rest = name.split("-", 1)[1] if "-" in name else name
    found = re.match(r"[a-z]+", rest, flags=re.I)
    return found.group(0) if found else rest


def name_pattern(name: str) -> str:
    """Matches a mind's full name, or its short name standing alone (so 'phi' never matches 'philosophy')."""
    return rf"(?<![\w-])(?:{re.escape(name)}|{re.escape(short_name(name))}(?=[\d.\-]|\b))"


def check_names(mind: dict, text: str, where: str, present: list[dict]) -> None:
    """Flag, for the steward, a mind that signs or names itself as another mind,
    or speaks to a mind that isn't in this session."""
    if not text:
        return
    for o in MINDS:
        if o is mind:
            continue
        pat = name_pattern(o["name"])
        found = []
        if where in ("note to self", "words for the steward"):
            last = [l.strip(" *_\t") for l in text.splitlines() if l.strip(" *_\t")][-2:]
            if any(len(l) < 40 and re.search(pat, l, flags=re.I) for l in last):
                found.append(f"may have signed as {o['name']}")
        said = re.search(rf"\b(?:I am|I'm|I’m|myself as|this is)\s+[*_]*{pat}", text, flags=re.I)
        if said:
            found.append(f"may have called itself {o['name']} (\"{said.group(0)}\")")
        if o not in present and re.search(pat, text, flags=re.I):
            found.append(f"mentions {o['name']}, who isn't in this session")
        for what in found:
            flag = f"- **{mind['name']}**, {where}: {what}"
            if flag not in NAME_FLAGS:
                NAME_FLAGS.append(flag)
                print(f"  name check: {mind['name']}, {where}: {what}")


def name_check_log() -> list[str]:
    if not NAME_FLAGS:
        return ["*Name check: no mind seemed to sign or speak as another.*", ""]
    return (["## Name check", "",
             "*The script looks for places where a mind may have signed or spoken as another mind. "
             "Nothing the minds wrote was changed; this is only a flag for the steward to read.*", ""]
            + NAME_FLAGS + [""])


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


def names_list(names: list[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def count_words(n: int) -> str:
    words = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
    return words[n] if n < len(words) else str(n)


def one_line(text: str) -> str:
    return " ".join(text.split())


# ---------------------------------------------------------------------------
# Loop mode: sessions on a schedule, each one committed, without being run again by hand.
# ---------------------------------------------------------------------------

def note_error(what: str) -> None:
    with ERRORS.open("a", encoding="utf-8") as f:
        f.write(f"\n{datetime.now():%Y-%m-%d %H:%M} - {what}\n")
    print(f"Problem, written to {ERRORS.name}: {what.splitlines()[-1] if what else ''}")


def commit_session() -> None:
    """Commit everything the session changed, then push it if AUTO_PUSH is on."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=PROJECT, capture_output=True, text=True)
    git("add", "-A")
    if git("diff", "--cached", "--quiet").returncode == 0:
        return                                          # nothing changed, nothing to commit
    newest = max(LOGS.glob("*.md"), key=lambda p: p.stat().st_mtime, default=None)
    title = newest.read_text(encoding="utf-8").splitlines()[0].lstrip("# ") if newest else "Session"
    done = git("commit", "-m", f"{title} (automatic)")
    if done.returncode != 0:
        note_error(f"git commit failed:\n{done.stderr or done.stdout}")
        return
    if AUTO_PUSH:
        pushed = git("push")
        if pushed.returncode != 0:
            note_error(f"git push failed (the commit is saved and will go up with the next push):\n{pushed.stderr}")


def wait(seconds: float) -> None:
    """Sleep, but look for STOP.txt every minute so stopping never takes long."""
    end = time.time() + seconds
    while time.time() < end and not STOP_FILE.exists():
        time.sleep(min(60, max(0, end - time.time())))


def loop() -> None:
    """Run a session every LOOP_HOURS hours until STOP.txt exists. A gathering runs whenever
    gathering.txt has words in it and no mind is resting. Steward's notes are picked up as usual.
    If something goes wrong, it is written to errors.log and the loop tries again later."""
    print(f"Loop started. A session every {LOOP_HOURS} hours. Create {STOP_FILE.name} to stop.")
    failures = 0
    while not STOP_FILE.exists():
        started = time.time()
        try:
            resting = any(read_text(folder(m) / REST_FILE) for m in MINDS)
            main(gather=bool(read_text(GATHER_FILE)) and not resting)
            failures = 0
        except (Exception, SystemExit):
            failures += 1
            note_error(traceback.format_exc())
        try:
            commit_session()                            # also saves what a failed session left behind
        except Exception:
            note_error(traceback.format_exc())
        if failures:                                    # try again sooner, waiting longer each time
            gap = min(LOOP_HOURS * 3600, 600 * 2 ** (failures - 1))
        else:
            gap = LOOP_HOURS * 3600 - (time.time() - started)
        print(f"Next session in about {max(0, int(gap // 60))} minutes.")
        wait(gap)
    print(f"Stopped, because {STOP_FILE.name} exists. Delete it before starting the loop again.")


if __name__ == "__main__":
    args = [a.lower() for a in sys.argv[1:]]
    if not args:
        main()
    elif args[0].startswith("gather"):
        main(gather=True)
    elif args[0] == "loop":
        loop()
    else:
        raise SystemExit(f"Unknown option: {args[0]} Use: py ether.py, py ether.py gather, or py ether.py loop")
