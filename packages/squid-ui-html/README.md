# Squid UI HTML

Compose portable Squid UI documents as semantic HTML.

```python
import squid_ui as ui
import squid_ui.ext.html as html

planned = ui.planning.plan(ui.paragraph("Hello"), target=html.target())
output = html.Renderer().draw(planned.scene, plan=planned)
```

Use `html.Renderer(standalone=True)` for a complete page. The host handles browser
events and transport. To draw a serialized scene without the plan, pass
`asset_resolver=` to the renderer to supply HTTP(S) URLs for its assets.
