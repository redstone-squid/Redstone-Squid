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

Run `squid-i18n check --fix` beside your `pyproject.toml` to generate
`locales/en/messages.ftl` inside the package and check translations.
Use literal options in `NUMBER` and `DATETIME`, such as `NUMBER(price, currency="USD")`,
so the checker can validate them. See [the translation guide](https://github.com/redstone-squid/Redstone-Squid/blob/master/docs/i18n.md).
