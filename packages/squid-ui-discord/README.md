# squid-ui-discord

The discord.py adapter and application runtime for [`squid-ui`](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui/README.md).
It plans Documents for Discord, constructs discord.py message payloads from the
resulting Scenes, and sends or edits messages. A live message root coordinates that
cycle, dispatches interactions, and commits the presentation after delivery.

See [the rendering pipeline](https://redstone-squid.github.io/Redstone-Squid/squid-ui-architecture/#end-to-end-flow)
for how these stages fit together. Sessions, routing, challenges, and optional durability
support interfaces that need shared ownership or recovery after a restart.

The API is in alpha. [Build the wheels](https://redstone-squid.github.io/Redstone-Squid/squid-ui/#install-from-source) first.

```console
python -m pip install --find-links dist squid-ui-discord==0.1.0a1
python -m pip install --find-links dist 'squid-ui-discord[durable]==0.1.0a1'
python -m pip install --find-links dist 'squid-ui-discord[postgres]==0.1.0a1'
```

Install one runtime on each Discord client, then enter application code through an owner scope and
a declarative screen:

```python
import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui.ext.discord import Request, Screen


runtime = sd.install(bot)


class Counter(Screen):
    count: int = ui.state(0)

    def render(self) -> ui.LayoutNode:
        return ui.section(
            ui.paragraph(str(self.count)),
            ui.action_row(
                ui.action("Add", self.add, key="add"),
                key="counter-actions",
            ),
            title="Counter",
        )

    async def add(self, event: ui.PressEvent) -> None:
        self.count += 1


@sd.command()
async def counter(request: Request) -> Counter:
    return Counter()


bot.tree.add_command(counter)
```

Command decorators supply an owned request. Native commands can use `await sd.request(source)`
to infer the command's cog; component callbacks use typed events such as `sd.PressEvent` and obtain the root-owned request from `event.context`. Cog listeners without a
command binding use `await self.ui.request(source)`. Both resolvers share one request and ledger;
a missing or closed command-owner scope raises instead of extending the panel's lifetime.

A command can return a native Discord modal. For a portable form, call
`await request.form(spec, on_submit=callback)` before deferring. The callback receives
the submission interaction and raw values. In a mounted action, `await event.present_form(spec)`
uses the spec's own handler, validation, and retry policy.

Slash commands and `sd.Group.command` accept parameter metadata together in `options`, keyed by
Python parameter name. Types and defaults stay in the handler signature:

```python
from squid_i18n import tr
from squid_ui.ext.discord import Choice, Option


@sd.command(
    name=tr(t"lookup-name = lookup"),
    description=tr(t"lookup-help = Look up a build"),
    options={
        "kind": Option(
            name=tr(t"lookup-kind-name = kind"),
            description=tr(t"lookup-kind-help = Build category"),
            choices=[Choice("door", tr(t"lookup-door = Door"))],
        ),
    },
)
async def lookup(request: Request, kind: str = "door") -> str:
    return kind
```

Names, descriptions, and choice labels also accept plain strings and Discord `locale_str` values.
Fluent messages must be parameter-free declarations; the adapter retains them for the command tree's
translator. `Option(autocomplete=callback)` accepts a native Discord autocomplete callback or one
adapted with `sd.autocomplete()`. Choices and autocomplete cannot share an option. Native metadata
decorators still work; explicitly supplied option fields override them, and omitted fields preserve them.

Use `sd.ResponseSpec(live_updates=True)` on a screen, or pass `live_updates=True` when
presenting it, to schedule refreshes when its observed values change. The installed scheduler
works without a topic bus. `sd.Config(bus=...)` is optional: supply it when resources watch
external changes through `bus.topic("build", "42")`. The application publishes that topic after
updating the database; incoming remote events need a host-owned bridge.

`sd.install()` prepares the runtime. Enter `runtime.running()` inside the bot context
to start its services before opening panels and close live panels while the client is
still available.

```python
async def main(token: str) -> None:
    async with bot, runtime.running():
        await bot.start(token)
```

Applications with their own task group can use `await tasks.start(runtime.run)` and
`await runtime.close()` to manage shutdown themselves.

Use `sd.v2` with `sd.DISCORD_V2_DPY27` or `sd.classic` with `sd.DISCORD_V1_DPY27`
to describe exact Discord layouts.

`Screen[ResultT, OwnerT]` declares a result type and an optional owner type.
Set access and timeout in `policy = sd.ResponseSpec(...)`. For session identity
and admission, supply `session=sd.SessionSpec(...)` in the policy. Names default
to the concrete screen class. Choose a name for shared or durable sessions.

Discord drops an interaction that gets no response within 3 seconds, and stops accepting edits
to a private message 15 minutes after the last press. `discord_latency` sets how early to act on
both, 1.5 seconds by default. Raise it for a slow connection with
`sd.Config(defaults=sd.MessageRootDefaults(discord_latency=2))`. A `timeout` over 900 seconds
outlasts the second limit, so the message can't show that the screen expired.

Open a screen with `Request.respond`, `Scope.send` or `Scope.edit`. The latter two
use the runtime's default translations. Pass `localization=` with the reader's
locale and catalogs to override them.

Use `self.open_child(event, child, on_result=...)` to open a child with its own admission
policy and a lifetime bounded by the parent. Children call `self.complete(event, value)` or
`self.cancel(event)`; completion reaches a fresh parent action after the child's action commits
and releases its lock. All `event.on_success` continuations follow that same ordering.
A failed result callback leaves the child available for retry. `on_cancel` receives a `Cancelled`
reason without interaction authority. Commands can await `screen.wait()` for `Completed(value)`
or `Cancelled`; waiting inside an active UI action transaction is rejected.

`screen.act(request, action)` runs an action on an open screen for another interaction, such
as a slash command. `sd.ScreenCommand` builds on it: a screen that implements
`command_input(command)` takes the command's value. The command offers suggestions from the
reader's most recently used such screen in the channel, and delivers the pick through
`screen.act`. `request.mention(command)` and `screen.mention(command)` give the text that puts
a command in the reader's message box, through the client's `sd.CommandTree`.

`root.close_reason` and `screen.close_reason` expose an `sd.CloseReason` once message
closure is accepted, including during the final render. They are `None` while the root
is open. Reasons distinguish explicit closure, timeout, parent or scope closure,
replacement, runtime shutdown, and service failure. The first accepted reason stays
fixed even if another caller closes the root or cleanup fails. Cleanup errors remain
observable through `root.wait()`.

Use `screen.expired` to render a message for a timeout or shutdown. Controls that go to a route
stay usable then. Return a `RouteRef` from `screen.resume_at()`, or set `screen.opened_from`, to
end the closed message with a Continue button. The screen's `outcome` is
separate: saving can produce `Completed(value)` and cancelling can produce
`Cancelled(USER)`, while both close the message with `CloseReason.CLOSED`.

Migration: replace preset screen bases and class policy fields with `Screen` and a
`ResponseSpec`. `Screen[Owner]` becomes `Screen[None, Owner]`. Access the live session through
`screen.session`, and the declaration through `Screen.policy.session`. Inherited policy is an
ordinary immutable value; use `Base.policy.overlay(...)` to extend it explicitly.

Install `sd.devtools.DevTools` as a Cog. **Inspect UI** opens a message directly.
`/dev ui` lists live messages in a private response. In guilds the prefix command directs
you to the slash command. An authorized host command can also call
`await sd.devtools.open_devtools(ctx, runtime=devtools_runtime)`.

Select a component or control to inspect its state, layout, activity and performance.
**Refresh** rereads the inspector. **Export** saves a redacted snapshot for the browser.
Keep raw downloads under **Details** private. **Runtime** groups operational tools.
`sd.devtools.runtime.DevToolsPolicy()` is read-only by default. Mutations require
`full_access()` or an explicit `allow(...)` list.

Storage stays optional. Importing `squid_ui.ext.discord` without a durability extra does not import or
require `squid-storage`.

- [Quickstart](https://redstone-squid.github.io/Redstone-Squid/squid-ui-quickstart/)
- [How a screen updates](https://redstone-squid.github.io/Redstone-Squid/squid-ui-architecture/)
- [Classic-message guide](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui-discord/docs/classic-messages.md)
- [Migration guide](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui-discord/docs/migrating.md)

## Querying rendered Discord UI

`testing.query(view, selector)` inspects native Discord views, modals, or items without
rendering. String selectors use Discord class names and native attributes:

```python
from squid_ui.selectors import select
from squid_ui.ext.discord import testing

save = testing.query(view, 'Button[label="Save"]').one()
assert testing.query(view, select(save.node)).one().node is save.node
```

The adapter preserves rows, containers, section accessories, modal labels, select
options, and gallery items. Attributes such as `custom_id` and `disabled` keep their
Discord meanings; custom IDs are not decoded into semantic keys.

Inside `async with testing.stage(...) as staged`, use a screen the way a reader does:
`await staged.press("Save")` presses the button with that label and
`await staged.select(["Alice"])` picks from the menu that offers it. Both fail if several
controls match. `staged.query('Button')` inspects
currently delivered native views, including continuation messages. It does not render
pending component changes. Pass `view=candidate_view` explicitly to inspect a candidate.
For scoped queries or ordering comparisons, capture `testing.index_tree(view)` or
`staged.index()` once and query that index; matches belong to that capture.

Devtools command metadata carries a `chrome_field` entry in `locale_str.extras`.
A host `app_commands.Translator` can resolve that field from its application-owned
`Chrome` for the requested locale. Without a translator, commands use English defaults.
