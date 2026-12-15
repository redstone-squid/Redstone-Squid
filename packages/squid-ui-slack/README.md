# squid-ui-slack

The Slack SDK renderer for [`squid-ui`](https://pypi.org/project/squid-ui/). It turns planned
Slack message, modal, and App Home scenes into `slack-sdk` Block Kit models without owning a
client, listener, network connection, or delivery lifecycle.

Use absolute HTTP(S) links in Markdown. Images need a public HTTPS URL and a nonempty `description`.

The default adapter supports Slack SDK 3.43 through 3.48. Its `SDK343` target names retain
the original compatibility baseline.

```console
pip install squid-ui-slack==0.1.0a1
```

Plan with one of the package targets, then draw the result and hand it to the Slack client your
application already owns:

```python
import squid_ui as ui
import squid_ui.ext.slack as slack

document = ui.stack(ui.heading("Build review"), ui.paragraph("Ready for review."))
result = ui.planning.plan(document, target=slack.SLACK_MESSAGE_SDK343)
payload = slack.MessageRenderer().draw(result.scene, plan=result)
await client.chat_postMessage(channel=channel_id, **payload.to_kwargs())
```

`ModalRenderer` and `HomeRenderer` return `slack_sdk.models.views.View` objects suitable for
`views_open` and `views_publish`. For downloads, all three renderers try `asset_resolver` first,
then a `StoredAsset` in the supplied plan. Supply public HTTPS URLs. This package never uploads files.
