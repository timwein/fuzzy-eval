# Lessons

Rules written after a correction from the owner, or after a mistake caught before it shipped.
Read these at the start of a session.

## 2026-12-18

1. **A grading note lists what a strong answer does.** Name each thing it must say, each thing
   it must not claim, and where in the inputs each comes from. A one-line outcome ("the reader
   could redo the sum") is too thin to grade against. Check every point against the frozen
   input before writing it, and tell the owner when the input says more than the note does.
2. **When reporting a gap, name the fix.** Saying a check is missing is half the job. If a
   standard mechanism closes it (a `commit-msg` hook sees the commit message; a `pre-commit`
   hook does not), say so in the same breath.
3. **A report of done work lists what is thin.** Next to what passes, say what was skipped,
   stubbed, only mocked, tested weakly or never run for real, step by step, without being asked.
4. **Run every test before every commit.** Running only the test file for the code just
   changed let one commit go in with a failing test in another file (caught one step later,
   before anything was pushed, and folded back in). A change to shared behaviour can break a
   test anywhere. Before a pull request, check each commit on its own.
5. **A guard reads everything it is given.** The commit-message check skipped text below a
   scissors line because git "drops it". git drops it only with some settings. Never skip
   input on the strength of what another tool will do later: read it all, and explain a
   finding that may be a false alarm.
6. **Check a name in every form people write it.** A term found only as typed is missed
   inside an identifier, a slug or a possessive. When one place (file names) gets a looser
   rule, ask whether every other place (file text, commit messages) needs it too.
7. **One damaged record must not lock the tool.** A file that grows by appending can end in
   half a line. Whatever reads it at start-up has to survive that, use the rest, and say
   which line to delete.
8. **Split JSON Lines at the line feed, never with `str.splitlines`.** U+2028, U+2029 and
   U+0085 sit unescaped inside a JSON string, and `splitlines` breaks at each of them.
9. **A test that stays green when the code is broken pins nothing.** After writing a test,
   break the behaviour once and watch the test fail. An independent reviewer found seven
   behaviours with a test that passed either way.

## 2026-12-19

10. **A guard that cannot look must refuse, not pass with a note.** The hooks used to check
    paths only when `FUZZY_EVAL_DATA` was not set where git ran, and print a note nobody reads
    in a git app. The owner's rule: a hard rule must not depend on which app runs git. When a
    check lacks what it needs, it fails and says what to set. A pass with a note is kept only
    where someone chose it, as CI does.
11. **When a run does not fit the cap, never offer to drop tasks.** The task set is what is
    being measured, so leaving one out changes the result. Say what the whole set costs, say
    that the cap is the owner's to move, and stop there.
12. **Ask git what it does before building on it.** A probe showed that `git rev-list` lists
    nothing, without an error, for a tag that points at a file, and that a remote's name is
    read as a pattern. Both would have been silent holes in the push check. Probe the command
    with the odd inputs first; a guess from memory is not evidence.
13. **A check compares against the thing itself, not a local record of it.** The first push
    check left out what the last fetch said the remote had. That record goes stale, and the
    review showed three ordinary ways it lets a push through unread. Ask the remote. The same
    review showed that reading "the commit" meant reading only its message and files, while a
    push also sends who wrote it and whatever a tag carries: list what is sent from the stored
    object, not from what the usual commands show.
14. **Commit each piece when its tests pass.** This change sat uncommitted through two
    designs, so splitting it into reviewable commits had to be done afterwards from the
    finished files. Commit the working step before starting the next one.
