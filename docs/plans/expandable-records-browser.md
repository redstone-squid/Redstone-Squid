# Expandable records in the catalogue

## 1. Check an exact opening

Add **Check an opening** beside the records size filter. Keep the filter for
browsing published categories at any depth. The lookup accepts any width and
height, with an editable depth defaulting to 1. Show the selected competition
and criterion by name, including the edition and version scope.

Give each lookup a shareable URL that restores the opening and competition.
Use `POST /v1/records/lookup/door` even when the catalogue has no row for that
size or only has rows for other criteria. Show the holder and any ties for a
ranked result. Surface comparison gaps when they could affect the ranking. If
there is no holder, distinguish no matching configuration from insufficient
evidence. Where known, say whether the opening itself is uncertain or the build
is missing the measurement needed for this criterion. Keep existing record
links working.

## 2. Browse published winning ranges

The Doors catalogue links to **Across opening sizes**, which lists published
competitions, opening formulas, bounds and holders from
`GET /v1/records/regions/door`.

Once exact lookup is available on the web, link each selected opening to the
lookup for the same competition. Link back when a published range covers it.

## Discover all competitions at an opening

The exact lookup answers one named competition at a time. If visitors need to
start with an opening alone and discover every matching competition, add a
backend query that filters competitions by opening before pagination. Both
frontend changes above can ship independently of that query.
