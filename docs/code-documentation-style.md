# Comments and docstrings

Write for an engineer who knows Python and is new to this part of Squid.

**At the interface**, explain what the caller needs to know. Start with one
sentence. Include units, missing values, ordering, side effects or transaction
boundaries when they affect how someone uses the code. Let the signature carry
the types. Use Google-style sections when they make a detail easier to find.

```python
async def claim_next(self, *, lease_seconds: float) -> Job | None:
    """Reserve the oldest available job until its lease expires.

    Commit the transaction before starting work. If the worker stops before
    finishing, another worker can claim the job when the lease expires.

    Returns:
        The reserved job, or None if no job is available.
    """
```

**Beside the implementation**, explain the decision a future editor might undo.
For example, `# Sort before hashing so query order cannot invalidate the cache.`
Keep issue links with workarounds. In tests, explain unusual setup and timing.

Use the same names as the code. If two kinds of session appear together, say
“voting session” and “database session”. For complicated rules, give one example
where two plausible interpretations produce different results.

Before committing, check the example and the failure paths against the code.
Model docstrings can become database comments and command docstrings can appear
in Discord help. Edit the source of generated text. Leave applied migrations alone.

See [PEP 257](https://peps.python.org/pep-0257/), the
[Google Python guide](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings)
and [web examples](../web/code-documentation-style.md).
