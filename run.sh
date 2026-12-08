#!/usr/bin/env bash
# 用法：./run.sh crawl | digest | bot | chat-id | test | list
cd "$(dirname "$0")"
export PYTHONPATH="$PWD/.deps${PYTHONPATH:+:$PYTHONPATH}"
mkdir -p logs
exec python3 -m eventbot "$@"
