#!/bin/sh
set -eu
umask 077
exec python -m app.ops.bootstrap "$@"
