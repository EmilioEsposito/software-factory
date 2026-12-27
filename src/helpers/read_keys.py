# /// script
# requires-python = "==3.13.*"
# dependencies = ["onepassword-sdk==0.5.0"]
# ///
"""Print the keys that the worker may use, from one 1Password Environment, as JSON.

platforms/common.py starts this as a program of its own, with the names of the keys and with nothing in its
environment but the token of the service account. So the packages of 1Password never run in the
program that can act as the bots. They need Python 3.13, whatever the repository uses.
"""

import asyncio
import json
import os
import sys

SETTING = "worker_keys in .github/software-factory/settings.toml"
UNUSED = "The factory's 1Password Environment has keys that the settings do not name: "
UNUSED_FIX = f". The worker does not get them. Add them with their hosts to {SETTING}, or delete them in 1Password."


async def read(client, names: set[str]) -> dict[str, str]:
    """Read these keys, unless the account can reach anything else or one of them is not there.

    Another key in the Environment only gets a warning, so that the owner can add one before
    the settings name it. Its value never leaves this program.
    """
    environments = await client.environments.list()
    if len(environments) != 1 or await client.vaults.list():
        sys.exit(
            "the service account has to reach exactly one Environment and no vault. Its access cannot be "
            "changed, so create a new one in 1Password and save its token as OP_SERVICE_ACCOUNT_TOKEN"
        )
    found = await client.environments.list_secrets(environments[0].id, reveal=True)
    there = sorted(key.name for key in found)
    if missing := sorted(names - set(there)):
        sys.exit(
            f"the factory's 1Password Environment lacks {', '.join(missing)}. Add what is missing there, "
            f"or remove it from worker_keys or worker_mcps in the settings. The Environment has {', '.join(there) or 'nothing'}"
        )
    if twice := sorted({name for name in there if there.count(name) > 1}):
        sys.exit(
            f"the factory's 1Password Environment has {', '.join(twice)} more than once. Keep only one there"
        )
    if more := [name for name in there if name not in names]:
        print(f"{UNUSED}{', '.join(more)}{UNUSED_FIX}", file=sys.stderr)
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
        sys.exit(
            f"1Password did not answer as expected ({type(error).__name__}). Run it again. If that does not "
            "help, check in 1Password that the service account of OP_SERVICE_ACCOUNT_TOKEN still works"
        )
