# Scope creator and filter follows

Not started. A follow-up to the standings merge.

A record follow names one title and one scope: `all_time`, an alias such as
`up_to_date`, or a release ID. Creator follows and record-filter follows name no
scope, so they fire for a change in any scope, old releases included. Someone
following a creator hears about a holder change at Java 1.16.5 as loudly as one
at all-time.

Let these follows choose their scopes, the same keys a record follow takes,
defaulting to all-time and `up_to_date`. Matching already resolves aliases
when an event is read (`squid/core/notifications`), so the work is mostly the
stored scope, the follow controls in the bot and on the web, and a migration
that gives existing follows the default.
