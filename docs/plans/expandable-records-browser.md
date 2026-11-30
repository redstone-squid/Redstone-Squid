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

Use the published regions from `GET /v1/records/competitions/door`. Start with
smallest doors at a fixed height and depth. Show the holder and the widths
where it wins, including ties, gaps, and steps between eligible widths. Link
each selected width to the exact lookup for the same competition. Link back
from the lookup to a published range when it covers that opening.

Remove category totals from the build-kind tabs. Keep the filtered result count
beside pagination.

## Discover all competitions at an opening

The exact lookup answers one named competition at a time. If visitors need to
start with an opening alone and discover every matching competition, add a
backend query that filters competitions by opening before pagination. Both
frontend changes above can ship independently of that query.
