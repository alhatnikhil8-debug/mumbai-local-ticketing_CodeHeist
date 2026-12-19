#!/usr/bin/env bash
docker start grafana-mcp 2>/dev/null || docker run -d \
  --name grafana-mcp \
  --network host \
  -e GRAFANA_URL=http://127.0.0.1:3000 \
  grafana/mcp-grafana:latest \
  --transport streamable-http \
  --address 127.0.0.1:8000 \
  --disable-write \
  --usage-stats disabled
