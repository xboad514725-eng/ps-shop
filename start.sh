#!/usr/bin/env bash
# تشغيل على لينكس أو راسبيري باي
cd "$(dirname "$0")" || exit 1
exec python3 server.py "$@"
