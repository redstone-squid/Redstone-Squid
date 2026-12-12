"""Private integration points for packages that build on squid-reactivity.

Storage and notification implementations are exported here for closely coupled
integrations. These names may change in any release; applications should use the
public squid_reactivity API.

For example, squid-replication uses them to connect its own lifecycle
to reactive storage and subscriptions.
"""

from squid_reactivity._cells import SubscriberRegistry
from squid_reactivity._cells import _Cell as Cell

__all__ = [
    "Cell",
    "SubscriberRegistry",
]
