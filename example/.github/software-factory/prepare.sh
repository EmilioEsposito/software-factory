#!/bin/sh
# Runs in the folder of this repository, before the factory installs packages or asks Logfire. The
# argument is the name of the job: resolve, task or investigate. The other jobs do not run it.
set -eu

# This repository needs nothing. Another one could change here which certificates it trusts.
echo "Nothing to prepare for $1"
