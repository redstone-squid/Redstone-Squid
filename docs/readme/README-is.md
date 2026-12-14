# Redstone Squid

Með Redstone Squid geturðu skoðað redstone-smíðar í Minecraft, sent inn
eigin smíði til yfirferðar og séð hvaða smíðar eiga met.

[Bjóddu botninum á Discord-þjóninn þinn](https://discord.com/oauth2/authorize?client_id=528946065668308992&scope=bot&permissions=8)
og prófaðu `/build browse`, `/build submit` eða `/records`. Stjórnendur geta
valið í hvaða rásir botninn birtir met með `/server-settings`.

## Prófaðu viðmótið í tölvunni þinni

Settu upp [uv](https://docs.astral.sh/uv/) og [just](https://github.com/casey/just).
Keyrðu eftirfarandi skipanir í rót verkefnisins.

```sh
just init
just dev-bot
```

Opnaðu [forskoðunina](http://127.0.0.1:8003) í vafra. Þú getur breytt
sýnigögnum án þess að tengjast Discord eða setja upp gagnagrunn.

[Leiðbeiningar fyrir forritara](../../.github/CONTRIBUTING.md) og
[uppsetning með Docker](../public/docker.md) eru á ensku.
Eigin uppsetning notar sérstakan gagnagrunn.
