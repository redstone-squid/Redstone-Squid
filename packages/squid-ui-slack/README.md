# squid-ui-slack

Render [Squid UI](https://github.com/redstone-squid/Redstone-Squid/blob/master/packages/squid-ui/README.md) messages, modals and App Home
views as Slack Block Kit models. The package installs a supported Slack SDK.
[Build the wheels](https://redstone-squid.github.io/Redstone-Squid/squid-ui/#install-from-source) first.

```console
python -m pip install --find-links dist squid-ui-slack==0.1.0a1
```

Pass the payload to your application's synchronous Slack client.

```python
from slack_sdk import WebClient

import squid_ui as ui
import squid_ui.ext.slack as slack


def post_review(client: WebClient, channel_id: str) -> None:
    document = ui.stack(ui.heading("Build review"), ui.paragraph("Ready for review."))
    result = ui.planning.plan(document, target=slack.message())
    payload = slack.MessageRenderer().draw(result.scene, plan=result)
    client.chat_postMessage(channel=channel_id, **payload.to_kwargs())
```

To restrict SDK versions or capabilities, pass the same `slack_sdk_adapter_profile`
as `adapter=` to both `slack.message` and `slack.MessageRenderer`.
Use HTTP(S) links in Markdown. Images need public HTTPS URLs and a `description`.

`ModalRenderer` and `HomeRenderer` return `slack_sdk.models.views.View` objects suitable for
`views_open` and `views_publish`. For downloads, all three renderers try `asset_resolver` first,
then a `StoredAsset` in the supplied plan. Supply public HTTPS URLs. This package never uploads files.
