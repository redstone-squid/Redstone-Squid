# Squid UI

Describe a screen once in Python. Each adapter plans a layout within its
platform's limits. The Discord adapter handles interactions and updates
messages when state changes. For Slack and HTML, your application handles
delivery and user input.

| Package | Use it to |
| --- | --- |
| [`squid-ui`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui/README.md) | Describe components and [plan a layout](squid-ui-architecture.md) |
| [`squid-ui-discord`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui-discord/README.md) | [Build an interactive Discord screen](squid-ui-quickstart.md) |
| [`squid-ui-slack`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui-slack/README.md) | [Render Slack Block Kit](squid-ui-slack-quickstart.md) |
| [`squid-ui-html`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui-html/README.md) | [Render semantic HTML](squid-ui-slack-quickstart.md#html) |
| [`squid-ui-widgets`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui-widgets/README.md) | Compose editors, browsers, wizards and polls |
| [`squid-i18n`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-i18n/README.md) | Translate messages with Fluent catalogs |
| [`squid-reactivity`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-reactivity/README.md) | [Track changes and group writes in transactions](reference/squid-reactivity.md) |
| [`squid-storage`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-storage/README.md) | Persist sessions and application state |
| [`squid-replication`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-replication/README.md) | Merge edits from multiple replicas |

## Install from source

Use Python 3.14 or newer. The alpha packages share one version and the APIs
may change. Build the matching wheels from a [repository checkout](https://github.com/redstone-squid/Redstone-Squid)
with Git and uv installed. Git is also needed to install the pinned Fluent compiler.

```console
python -m scripts.build_squid_ui_dist dist
```

From the same directory, install the packages you need in your application's
virtual environment. For example, to use the core with the HTML adapter, run

```console
python -m pip install --find-links dist squid-ui-html==0.1.0a1
```
