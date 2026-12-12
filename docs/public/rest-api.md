# Use the REST API

Start with `GET /v1/capabilities` on your instance. It reports the API version,
supported features, and submission protocol range. `/v1` identifies the protocol
generation. Read the OpenAPI document at `/schema/openapi.json` on the instance
you intend to call. It reports the same HTTP API version as capabilities.
Minor releases add operations or fields within a generation. Existing clients
should tolerate additional response properties. Deprecated operations in
OpenAPI identify routes with a successor.

Feature identifiers let independently released clients check what they can use.
For example, `build-edit-review-link` advertises the review URL on a pending
edit and `record-recomputations` advertises the recomputation collection.
Submission clients also check their protocol version against the advertised
inclusive minimum and maximum.

## Read the catalogue

Approved builds are public. In a default local Compose deployment, this request
lists doors up to four blocks wide, newest build ID first.

```sh
API=http://localhost:8000
curl -sS --get "$API/v1/builds" \
  --data-urlencode category=Door --data-urlencode width_max=4 \
  --data-urlencode sort=id --data-urlencode page_size=20
```

The page contains `items`, `total`, `next`, and `prev`. To advance, keep the same
filters, sort, and page size. Copy the non-null field from `next` into the query
as either `cursor` or `offset`. Stop when `next` is null. Send opaque cursors with
URL encoding. Ranked search at `GET /v1/search?q=...` uses offsets.

| What you want | Build listing | Record listing |
| --- | --- | --- |
| Door builds or door records | `category=Door` | `build_kind=door` |
| A particular release | `version_id` from `GET /v1/versions`. Repeat the parameter to select several. | `version` takes one release ID or alias. Use `GET /v1/records/versions` to see the choices. |
| Measurement bounds | `width_max` in blocks, `opening_time_max` in game ticks | Same parameter names and units |

## Authenticate a service

For an operation that lists `ApiCredential` in OpenAPI, ask your instance
operator for a key with the required permission scopes. Send the token in
`Authorization: Bearer <token>` over HTTPS. Store it when issued. Operators can
look up its public ID and usage later.

Operators can run the following commands in the API environment with
`SQUID_API_KEY_PEPPER` configured. Supply a future expiry as an ISO 8601
timestamp with a UTC offset and the owning account's numeric ID.

```sh
python -m squid.api.keys issue --label catalogue-reader --scope build.submission.read \
  --owner "$ACCOUNT_ID" --expires-at "$EXPIRES_AT"
python -m squid.api.keys list
```

For rotation, issue a replacement, switch the integration to it, and confirm a
request succeeds. Retire the old key with `python -m squid.api.keys revoke "$OLD_KEY_ID"`.
An owned key's authority is limited by both its scopes and its owner's current permissions.

## Edit a build and follow its review

Use a signed-in browser session for `PATCH /v1/builds/{build_id}`. In a
same-origin frontend, read the approved build as the user begins editing, and
keep the returned ETag, including its quotes. This example takes `buildId` from
the selected build and `description` from the user's edit.

```js
const url = `/v1/builds/${buildId}`;
const current = await fetch(url);
if (!current.ok) throw new Error(`Build read failed (${current.status})`);
const etag = current.headers.get("ETag");
if (!etag) throw new Error("Missing build revision");

const csrf = await fetch("/v1/auth/csrf");
if (!csrf.ok) throw new Error(`Session check failed (${csrf.status})`);
const { csrf_token } = await csrf.json();
const edit = {
  method: "PATCH",
  headers: {
    "Content-Type": "application/json",
    "CSRF-Token": csrf_token,
    "If-Match": etag,
    "Idempotency-Key": crypto.randomUUID(),
  },
  body: JSON.stringify({ description }),
};
const result = await fetch(url, edit);
```

- **200** means the change was applied. Read the updated build from the body.
- **202** means a vote was opened. Follow the returned `review_url` to check
  the vote before showing the change as approved.
- **412** means the precondition failed. Fetch the build again and let the user
  reconcile their edit with the current revision before submitting a new request.
  Omitting `If-Match` applies the edit against the latest state.

If the connection drops before you receive a response, retry within 24 hours
using the same caller and the saved `url` and `edit` values. Keep the method,
path, raw query string, body bytes, content type, revision, and idempotency key.
Reformatting JSON or reordering query parameters changes the fingerprint.
Use a fresh key for a new edit.

## Handle errors

Use the HTTP status and the `code` in an `application/problem+json` response to
choose recovery behavior. A validation problem can identify the offending fields
in `context.fields`. On `429`, wait the number of seconds in `Retry-After`.
When reporting a failure, include the operation, status, and response
`Request-Id` so the operator can find the request in logs or traces.
