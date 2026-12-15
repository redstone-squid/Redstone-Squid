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

Use matching versions of the packages with Python 3.14 or newer. The Python
APIs may change during alpha.
