# /// script
# requires-python = "==3.13.*"
# dependencies = ["onepassword-sdk==0.5.0"]
# ///
"""Print the keys that the worker may use, from one 1Password Environment, as JSON.

agents.py starts this as a program of its own, with the names of the keys and with nothing in its
environment but the token of the service account. So the packages of 1Password never run in the
program that can act as the bots. They need Python 3.13, whatever the repository uses.
"""

import asyncio
import json
import os
import sys

UNUSED = "1Password has keys that worker_keys does not name: "


async def read(client, names: set[str]) -> dict[str, str]:
    """Read these keys, unless the account can reach anything else or one of them is not there.

    Another key in the Environment only gets a line in the log, so that the owner can add one before
    the settings name it. Its value never leaves this program.
    """
    environments = await client.environments.list()
    if len(environments) != 1 or await client.vaults.list():
        sys.exit("the service account has to reach exactly one Environment and no vault")
    found = await client.environments.list_secrets(environments[0].id, reveal=True)
    there = sorted(key.name for key in found)
    if len(set(there)) != len(there) or not names <= set(there):
        has = ", ".join(there) or "nothing"
        sys.exit(f"worker_keys and the Environment differ, which has {has}")
    if more := [name for name in there if name not in names]:
        print(f"{UNUSED}{', '.join(more)}", file=sys.stderr)
    return {key.name: key.value for key in found if key.name in names}


async def main() -> None:
    from onepassword import Client

    token = os.environ.pop("OP_SERVICE_ACCOUNT_TOKEN")
    client = await Client.authenticate(
        auth=token, integration_name="Software factory", integration_version="1.0.0"
    )
    print(json.dumps(await read(client, set(sys.argv[1:]))))


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(main(), 60))
    except Exception as error:  # Its text could quote what it got.
        sys.exit(f"1Password did not answer as expected ({type(error).__name__})")
