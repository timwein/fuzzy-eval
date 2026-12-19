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
