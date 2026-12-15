# Squid i18n

Declare Fluent messages with a string or t-string. Give each message a name
inside the declaration or pass it as `key=`.

```python
from squid_i18n import NUMBER, md_tr, tr

count = 2
message = tr(t"build-count = {NUMBER(count)} builds")
label = tr("Save", key="save")
formatted = md_tr(t"build-count-formatted = **{NUMBER(count)}** builds")
```

Both `tr` and `md_tr` return deferred `Text`. Use `tr` for plain text and `md_tr`
for Markdown. Interpolated strings remain literal in both.

Messages resolve only when a reader's localization is available. See the repository's
`docs/i18n.md` for authoring, extraction, catalog validation, and translation updates.
