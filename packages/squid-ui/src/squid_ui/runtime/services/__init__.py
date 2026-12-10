"""Run shared services for as long as their owner needs them.

A ManagedService describes background work, such as following live updates.
A ServiceOwner decides when that work starts and stops; components use an owner
to tie service runs to their mounted lifetime. UIExecutionHost supplies the task
group that runs those services and waits for their cleanup during shutdown.

The service object can be shared with other components without transferring
ownership. Each activation creates a separate ServiceRun handle, so a waiter can
observe one run even if the service is later stopped and started again.
"""

from squid_ui.runtime.services.host import ServiceFailure as ServiceFailure
from squid_ui.runtime.services.host import UIExecutionHost
from squid_ui.runtime.services.lifecycle import ServiceLifecycle
from squid_ui.runtime.services.owner import ServiceOwner
from squid_ui.runtime.services.runs import ManagedService, ServiceRun, ServiceRunStatus

_ServiceLifecycle = ServiceLifecycle

__all__ = ["ManagedService", "ServiceOwner", "ServiceRun", "ServiceRunStatus", "UIExecutionHost"]
