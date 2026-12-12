"""Manage service credentials from a deployment with the API's configuration."""

import argparse
import asyncio
import json

from whenever import Instant

from squid.bootstrap import create_api_runtime
from squid.config import load_api_process_config, load_or_exit
from squid.core.actors import ActingContext
from squid.core.errors import DomainError


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    issue = commands.add_parser("issue", help="Print a new token once.")
    issue.add_argument("--label", required=True)
    issue.add_argument(
        "--scope", action="append", required=True, help="Permission pattern. Repeat for multiple scopes."
    )
    issue.add_argument("--owner", type=int, help="Account whose permissions constrain this key.")
    issue.add_argument("--expires-at", type=Instant.parse_iso, required=True, help="Expiry timestamp with UTC offset.")
    commands.add_parser("list", help="List public key IDs, scopes, expiry, revocation, and last use.")
    revoke = commands.add_parser("revoke", help="Retire a key by its public ID.")
    revoke.add_argument("key_id")
    args = parser.parse_args()
    if args.command == "issue" and args.expires_at <= Instant.now():
        parser.error("--expires-at must be in the future")
    config = load_or_exit(load_api_process_config)
    async with create_api_runtime(config.runtime) as runtime:
        service = runtime.open(ActingContext.worker("api-key-operator")).api_keys
        if service is None:
            parser.exit(1, "Set SQUID_API_KEY_PEPPER to manage service credentials.\n")
        try:
            if args.command == "issue":
                issued = await service.issue(
                    label=args.label, scopes=args.scope, owner_account_id=args.owner, expires_at=args.expires_at
                )
                print(issued.token)
            elif args.command == "revoke":
                if not await service.revoke(args.key_id):
                    parser.exit(1, "Unknown key ID.\n")
            else:
                for key in await service.list_keys():
                    print(
                        json.dumps(
                            {
                                "key_id": key.key_id,
                                "label": key.label,
                                "owner_account_id": key.owner_account_id,
                                "scopes": sorted(scope.raw for scope in key.scopes),
                                "expires_at": key.expires_at.format_iso() if key.expires_at else None,
                                "revoked_at": key.revoked_at.format_iso() if key.revoked_at else None,
                                "last_used_at": key.last_used_at.format_iso() if key.last_used_at else None,
                            }
                        )
                    )
        except DomainError as exc:
            parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    asyncio.run(main())
