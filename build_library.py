"""
build_library.py — gathers public-domain reading for the minds of The Ether.

Run it once on your laptop (it needs internet; the minds themselves never do):

    python build_library.py

It downloads each book from Project Gutenberg, trims the Gutenberg license
text off the top and bottom, and cuts the book into short passages (about
250 words each) that a small model can read in one sitting. Passages land in:

    library/<shelf>/<book>/0001.txt, 0002.txt, ...

Other commands:

    python build_library.py --list            show every shelf and book
    python build_library.py --shelf wild      fetch only one shelf
    python build_library.py --sample          one random passage from the whole shelf
    python build_library.py --sample hearth   one random passage from one section

The library is one shared bookshelf: either mind can pull from any section.

Uses only Python's built-in modules, so there's nothing to pip install.
Everything here was published before 1929 and is public domain in the US.
"""

import truststore
import argparse
import random
import re
import sys
import time
import urllib.request
from pathlib import Path
truststore.inject_into_ssl()

# ---------------------------------------------------------------------------
# The shelves. Each book is (Gutenberg ID, folder name, title, why it's here).
# Add or remove books freely — the ID is the number in the book's Gutenberg URL.
# ---------------------------------------------------------------------------

SHELVES = {
    # The living world: patience, seasons, close attention, wonder.
    "wild": [
        (205,   "walden",            "Walden — Thoreau",                          "living simply, alone, by a pond"),
        (1022,  "walking",           "Walking — Thoreau",                         "wandering as a way of thinking"),
        (32540, "first-summer",      "My First Summer in the Sierra — John Muir", "pure joy in mountains and weather"),
        (365,   "little-rain",       "The Land of Little Rain — Mary Austin",     "desert life, California, scarcity"),
        (1408,  "selborne",          "Natural History of Selborne — Gilbert White", "a lifetime noticing one village's birds"),
        (944,   "beagle",            "Voyage of the Beagle — Darwin",             "a young mind seeing the world for the first time"),
        (1228,  "origin",            "On the Origin of Species — Darwin",         "how living things change and branch"),
        (29433, "nature",            "Nature — Emerson",                          "what the natural world means to a mind"),
    ],
    # Living together: cooperation, fairness, freedom, who decides.
    "commons": [
        (4341,  "mutual-aid",        "Mutual Aid — Kropotkin",                    "cooperation as a force in evolution"),
        (23428, "conquest-of-bread", "The Conquest of Bread — Kropotkin",         "sharing abundance"),
        (34901, "on-liberty",        "On Liberty — J. S. Mill",                   "where society's power over a person should end"),
        (46333, "social-contract",   "The Social Contract — Rousseau",            "why people agree to be governed"),
        (1404,  "federalist",        "The Federalist Papers",                     "designing checks and balances"),
        (71,    "civil-disobedience","Civil Disobedience — Thoreau",              "conscience versus law"),
        (23,    "douglass",          "Narrative of Frederick Douglass",           "dignity, learning to read, claiming freedom"),
        (3420,  "vindication",       "A Vindication of the Rights of Woman — Wollstonecraft", "who counts as a full person"),
    ],
    # The inner life: how to live, what matters, how to be good to others.
    "hearth": [
        (2680,  "meditations",       "Meditations — Marcus Aurelius",             "private notes on staying decent"),
        (45109, "enchiridion",       "The Enchiridion — Epictetus",               "what's in our control and what isn't"),
        (216,   "tao-te-ching",      "Tao Te Ching — Laozi",                      "softness, flow, leading by not forcing"),
        (3330,  "analects",          "The Analects — Confucius",                  "friendship, learning, good conduct"),
        (2017,  "dhammapada",        "The Dhammapada",                            "the mind as the root of everything"),
        (2388,  "gita",              "The Bhagavad Gita — Arnold translation",    "duty, doubt, and action"),
        (3600,  "montaigne",         "Essays — Montaigne",                        "a man getting to know himself on the page"),
        (2944,  "emerson-essays",    "Essays, First Series — Emerson",            "self-reliance, friendship, love"),
        (58585, "prophet",           "The Prophet — Kahlil Gibran",               "short sayings on love, work, children, death"),
        (7164,  "gitanjali",         "Gitanjali — Tagore",                        "song-poems of gratitude and longing"),
        (1322,  "leaves-of-grass",   "Leaves of Grass — Whitman",                 "celebrating every kind of life"),
    ],
    # Stories and play: imagination, humor, morals, belonging.
    "tales": [
        (21,    "aesop",             "Aesop's Fables",                            "tiny stories with a lesson — perfect for small models"),
        (2591,  "grimm",             "Grimms' Fairy Tales",                       "old stories about luck, kindness, and cunning"),
        (289,   "wind-willows",      "The Wind in the Willows — Grahame",         "friendship and home along a river"),
        (11,    "alice",             "Alice's Adventures in Wonderland",          "curiosity and nonsense"),
        (308,   "three-men-boat",    "Three Men in a Boat — Jerome K. Jerome",    "gentle comedy"),
        (84,    "frankenstein",      "Frankenstein — Mary Shelley",               "a made mind seeking belonging, and what its maker owes it"),
    ],
}

LIBRARY = Path(__file__).parent / "library"
RAW = LIBRARY / "_raw"            # untouched downloads, kept so re-runs are free
WORDS_PER_PASSAGE = 250           # small models do best with short readings
MIN_WORDS = 60                    # skip scraps like chapter headings


def download(book_id: int) -> str:
    """Fetch a book's plain text once and cache it."""
    RAW.mkdir(parents=True, exist_ok=True)
    cached = RAW / f"pg{book_id}.txt"
    if cached.exists():
        return cached.read_text(encoding="utf-8", errors="replace")
    url = f"https://www.gutenberg.org/cache/epub/{book_id}/pg{book_id}.txt"
    req = urllib.request.Request(url, headers={"User-Agent": "ether-library/1.0 (personal project)"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        text = resp.read().decode("utf-8", errors="replace")
    cached.write_text(text, encoding="utf-8")
    time.sleep(2)  # be polite to Project Gutenberg's servers
    return text


def strip_gutenberg(text: str) -> str:
    """Keep only the book itself, between the START and END markers."""
    start = re.search(r"\*\*\*\s*START OF (THE|THIS) PROJECT GUTENBERG.*?\*\*\*", text, re.I | re.S)
    if start:
        text = text[start.end():]
    end = re.search(r"\*\*\*\s*END OF (THE|THIS) PROJECT GUTENBERG", text, re.I)
    if end:
        text = text[:end.start()]
    return text.strip()


def to_passages(text: str) -> list[str]:
    """Group paragraphs into ~WORDS_PER_PASSAGE-word passages, never splitting a paragraph."""
    paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text)]
    paragraphs = [p for p in paragraphs if p]
    passages, current, count = [], [], 0
    for para in paragraphs:
        words = len(para.split())
        if current and count + words > WORDS_PER_PASSAGE * 1.5:
            passages.append("\n\n".join(current))
            current, count = [], 0
        current.append(para)
        count += words
        if count >= WORDS_PER_PASSAGE:
            passages.append("\n\n".join(current))
            current, count = [], 0
    if current:
        passages.append("\n\n".join(current))
    return [p for p in passages if len(p.split()) >= MIN_WORDS]


def build(shelves: list[str]) -> None:
    for shelf in shelves:
        for book_id, folder, title, _why in SHELVES[shelf]:
            out = LIBRARY / shelf / folder
            if out.exists() and any(out.iterdir()):
                print(f"  already have  {title}")
                continue
            try:
                passages = to_passages(strip_gutenberg(download(book_id)))
            except Exception as err:  # keep going if one book fails
                print(f"  ! could not get {title}: {err}")
                continue
            out.mkdir(parents=True, exist_ok=True)
            for i, passage in enumerate(passages, 1):
                header = f"From {title}\n\n"
                (out / f"{i:04d}.txt").write_text(header + passage + "\n", encoding="utf-8")
            print(f"  {len(passages):5d} passages  {title}")


def sample(shelf: str = "all") -> str:
    """One random passage. 'all' draws from the whole shared bookshelf."""
    root = LIBRARY if shelf == "all" else LIBRARY / shelf
    files = [f for f in root.rglob("*.txt") if RAW not in f.parents]
    if not files:
        sys.exit("The bookshelf is empty — run: python build_library.py")
    return random.choice(files).read_text(encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build The Ether's public-domain library.")
    parser.add_argument("--shelf", choices=SHELVES, help="fetch only this shelf")
    parser.add_argument("--list", action="store_true", help="show the shelves and books")
    parser.add_argument("--sample", nargs="?", const="all", choices=["all", *SHELVES], metavar="SHELF",
                        help="print a random passage (from any shelf unless you name one)")
    args = parser.parse_args()

    if args.list:
        for shelf, books in SHELVES.items():
            print(f"\n[{shelf}]")
            for _id, _f, title, why in books:
                print(f"  {title}  —  {why}")
        return
    if args.sample:
        print(sample(args.sample))
        return
    shelves = [args.shelf] if args.shelf else list(SHELVES)
    print(f"Building library in {LIBRARY} ...")
    build(shelves)
    print("Done.")


if __name__ == "__main__":
    main()
