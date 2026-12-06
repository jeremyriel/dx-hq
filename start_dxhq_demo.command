#!/usr/bin/env bash
# Opens the DX-HQ demo station (UIC, Chicago - synthetic logs). Your own data is not touched.
cd "$(dirname "$0")" || exit 1
exec ./start_dxhq.command --demo
