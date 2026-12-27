"""
series.py - a run of gatherings on one topic, without the steward in between.

    py series.py

Needs: series.txt        the opening words, reused at every gathering
       series_left.txt   how many gatherings are still to run, e.g. 4

Every time all minds are available, they gather. If any mind chose to rest,
a normal pair session runs instead and does not count. After each gathering,
each mind writes a summary, and the next gathering begins with all of them.
Create STOP.txt to stop. Uses the version of ether.py that has loop mode.
"""

import time
import traceback

import ether

LEFT = ether.PROJECT / "series_left.txt"
PROMPT = ether.PROJECT / "series.txt"
SUMMARIES = ether.PROJECT / "summaries"
CONTEXT_FOR_SERIES = 6144       # room for the summaries on top of a gathering


def opening() -> str:
    words = ether.read_text(PROMPT)
    done = sorted(SUMMARIES.glob("gathering-*.md"))
    if done:
        words += ("\n\nAt the end of the last gathering, each of you wrote a summary of it:\n\n"
                  + ether.read_text(done[-1]))
    return words


def summarize() -> None:
    newest = max(ether.LOGS.glob("*.md"), key=lambda p: p.stat().st_mtime)
    text = newest.read_text(encoding="utf-8")
    talk = text.split("\n## Conversation\n", 1)[1]
    for end in ("\n## The commons\n", "\n## Notes to self\n"):
        talk = talk.split(end, 1)[0]
    parts = []
    for mind in ether.MINDS:
        prompt = ether.read_text(ether.folder(mind) / "system_prompt.txt")
        reply, _ = ether.ask(mind, [
            {"role": "system", "content": f"{prompt}\n\nYou are {mind['name']}. Here is today's gathering:\n{talk}"},
            {"role": "user", "content":
                "Write a summary that all of you will read at the start of the next gathering. "
                "Say what was agreed, who disagreed and about what, and what is still undecided. "
                "Do not count something as agreed unless each mind said so. Under 120 words."}], 220)
        parts.append(f"{mind['name']}: {ether.one_line(reply)}")
    SUMMARIES.mkdir(exist_ok=True)
    number = text.split()[2]        # "# Session 26 (gathering)" -> "26"
    (SUMMARIES / f"gathering-{int(number):04d}.md").write_text("\n\n".join(parts), encoding="utf-8")


def run() -> None:
    if not ether.read_text(PROMPT):
        raise SystemExit("Write the opening words in series.txt first.")
    failures = 0
    while int(ether.read_text(LEFT, "0")) > 0 and not ether.STOP_FILE.exists():
        started = time.time()
        usual = ether.CONTEXT
        try:
            resting = any(ether.read_text(ether.folder(m) / ether.REST_FILE) for m in ether.MINDS)
            if resting:
                ether.main()
            else:
                ether.GATHER_FILE.write_text(opening(), encoding="utf-8")
                ether.CONTEXT = CONTEXT_FOR_SERIES
                ether.main(gather=True)
                LEFT.write_text(str(int(ether.read_text(LEFT)) - 1), encoding="utf-8")
                summarize()
            failures = 0
        except (Exception, SystemExit):
            failures += 1
            ether.note_error(traceback.format_exc())
        finally:
            ether.CONTEXT = usual
        ether.commit_session()
        if int(ether.read_text(LEFT, "0")) > 0:
            gap = ether.LOOP_HOURS * 3600 - (time.time() - started)
            if failures:
                gap = min(ether.LOOP_HOURS * 3600, 600 * 2 ** (failures - 1))
            ether.wait(gap)
    print("Series finished or stopped.")


if __name__ == "__main__":
    run()
