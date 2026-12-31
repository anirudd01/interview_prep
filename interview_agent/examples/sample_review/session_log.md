## Entry for progress/session_log.md

```markdown
## 2026-10-26 — ROUND_3: Python async + internals review (5 min, voice)

- Q16 (gather vs TaskGroup vs as_completed): partial — main distinctions mostly right, but missed the critical `gather` default: first exception propagates while sibling tasks keep running unless explicitly cancelled
- Q1 (MRO / C3 linearization): covered — concise and correct; remembered child-before-parent, base-order preservation, diamond/cooperative `super()`, and `__mro__`
- R2 Q48 (Redis distributed lock / Redlock): partial — knew `SET NX` with expiry and majority idea vaguely; missed token-checked atomic release and Redlock controversy until taught; fencing-token follow-up was correct

Takeaway: MRO moved from blank to usable; async and Redis locks improved but still fail on the exact failure semantics interviewers care about.
```

## Question-by-question review

### 1. R3 Q16 — What’s the difference between `asyncio.gather`, `TaskGroup`, and `as_completed`?

**His answer:** `gather` runs coroutines concurrently and returns results in input order. `TaskGroup` is the Python 3.11 construct that cancels siblings and raises an exception group if one fails. `as_completed` yields results as they finish.

**Verdict:** partial

**What was wrong or missing:** The top-level answer sounded good, but the follow-up exposed the missing key detail: with default `return_exceptions=False`, `gather` does **not** cancel the other awaitables when one raises. He guessed that it cancels siblings, which is exactly the dangerous misconception this question tests.

**The correction:** `asyncio.gather(*aws)` schedules/awaits many awaitables and returns results in the same order as the inputs. If one raises and `return_exceptions=False`, that first exception is propagated to the caller, but the other awaitables continue running unless `gather` itself is cancelled or you explicitly cancel them. `TaskGroup` gives structured concurrency: if any child fails, remaining children are cancelled, the block waits for cancellation cleanup, and exceptions are raised as an `ExceptionGroup`. `as_completed` is for consuming results in completion order, often useful for streaming partial results or first-success style logic.

**What a real interviewer would push on next:** “Show me code where `gather` leaks side effects after the first task fails. How would you rewrite it with `TaskGroup`, and how would you handle `CancelledError` correctly?”

---

### 2. R3 Q1 — Explain the MRO and C3 linearization.

**His answer:** MRO is the order Python uses to look up attributes across a class hierarchy. C3 ensures children come before parents, preserves the order of listed base classes, and in a diamond lets cooperative `super()` call each class once. You can inspect it with `__mro__`.

**Verdict:** covered

**What was wrong or missing:** Nothing material for a short spoken answer. He did not go into the exact merge algorithm, but the important invariants were there.

**The correction:** A strong answer says Python computes a linear order of classes for attribute lookup using C3 linearization. C3 preserves local precedence order, keeps subclasses before superclasses, and produces a monotonic order so subclasses do not reorder parent relationships unpredictably. In a diamond, this prevents duplicate base traversal and makes cooperative `super()` work if every class participates correctly. You inspect it with `Class.__mro__` or `Class.mro()`.

**What a real interviewer would push on next:** “Given `class D(B, C)` with `B(A)` and `C(A)`, what is `D.__mro__`? Now give me an example where Python refuses to create the class because the MRO is inconsistent.”

---

### 3. R2 Q48 — How would you implement a distributed lock with Redis, and what’s Redlock?

**His answer:** Use `SET` with `NX` and an expiry. Redlock uses multiple Redis nodes, but he was not sure of the details. Delete the key when done. After being taught fencing tokens, he correctly said the storage can reject writes with an older token so a stale lock holder cannot overwrite newer work.

**Verdict:** partial

**What was wrong or missing:** The first answer had the classic unsafe-release bug: deleting the key blindly can release another client’s lock after your TTL expires and someone else acquires it. Redlock details were vague, and the controversy/correctness limitations were missing until the interviewer supplied them.

**The correction:** The minimal Redis lock is `SET lock_key random_token NX PX ttl`. Release must be atomic: check that the stored value still equals your random token and delete only then, usually via Lua. Redlock tries to acquire the same lock on a majority of N independent Redis masters within a time budget, but it is controversial because pauses, clock drift, partitions, and TTL assumptions can still allow stale owners. For correctness-sensitive resources, use fencing tokens: every successful lock acquisition gets a monotonically increasing token, and the downstream resource rejects operations with older tokens.

**What a real interviewer would push on next:** “Walk me through the exact race caused by blindly deleting the lock. Then tell me where the fencing token is generated and where it is enforced if the protected resource is Postgres or S3.”

## Rating by topic

| Topic | Verdict | Score (1–5) | Why |
| --- | --- | ---: | --- |
| Python MRO / C3 | covered | 4 | Clean recovery from prior gap. Enough for most senior interviews unless they ask for the exact merge algorithm or inconsistent-MRO examples. |
| Asyncio task orchestration | partial | 3 | Knows the names and broad use cases, but missed `gather`’s default exception/cancellation behavior, which is the key production footgun. |
| Redis distributed locks | partial | 2 | Knows `SET NX` + TTL and understood fencing after explanation, but did not know safe token-based release or Redlock mechanics cold. |
| Precision under follow-up | partial | 3 | Initial answers were concise, but follow-ups exposed memorized summaries rather than fully internalized failure semantics. |

## Practice next

1. Re-run `scripts/async/` and specifically write a failing demo where one `gather` child raises while siblings keep mutating state; then rewrite it with `TaskGroup`.
2. Read `answers/ROUND_3_python_and_backend_advanced_answers.md` section B, especially R3 Q16–19. You need cancellation/error semantics cold, not just the API names.
3. Review `answers/ROUND_2_fundamentals_breadth_answers.md` R2 Q48 if present; otherwise write your own one-page answer for Redis locks: `SET NX PX`, random token, Lua release, Redlock majority, fencing tokens.
4. Continue `teach/W02_python_internals.md`: MRO is now passable, but metaclasses, descriptors, import system, weakrefs, and memory/GC are still largely untested.
5. Next voice quiz should hit existing Open misses: R3 Q2, R3 Q3, R3 Q15, and R2 Q48 again with a race diagram.

## Session facts

- Date: 2026-10-26
- Duration: 4m45s, logged as 5 min
- End reason: `end_session` tool; transcript says “candidate asked to stop,” though the assistant initiated stopping after the short quiz
- Number of questions: 3 main questions, plus 2 follow-ups
- Oddities: Very short session, so do not over-update broad skill levels. No obvious transcription issues. Interviewer correctly corrected `gather` semantics and Redis release semantics.
