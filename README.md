# Redstone Squid

Find Minecraft redstone builds, submit a design for review, or see which builds
hold a record. In Discord, try `/build browse`, `/build submit` or `/records`.

[Invite the bot](https://discord.com/oauth2/authorize?client_id=528946065668308992&scope=bot&permissions=8)
· [Using the bot](docs/public/use-the-bot.md)
· [REST API](docs/public/rest-api.md)
· [Íslenska](docs/readme/README-is.md)

Server admins can choose where records are posted with `/server-settings`.
[Self-hosting with Docker](docs/public/docker.md) gives you a separate catalogue.

## Try a change locally

Install [uv](https://docs.astral.sh/uv/) and [just](https://github.com/casey/just).
From the checkout, open the Discord build editor with sample data.

```sh
just init
just dev-bot
```

Open [the preview](http://127.0.0.1:8003), select **Unsaved changes** and press
**Review changes**. You can try the save without a Discord token, database or `.env`.

Working on the website? With Bun and Node installed, run `just dev-web` and open
[the catalogue](http://127.0.0.1:4322/builds).

See [Contributing](.github/CONTRIBUTING.md) for the API, tests and common changes,
[Squid UI](docs/public/squid-ui.md) for the Python framework, and
[Deployment](docs/deployment.md) for production.

[MIT license](LICENSE) · [Code of conduct](.github/CODE_OF_CONDUCT.md)
