#!/usr/bin/env bash
set -euo pipefail
P=/root/syf/data_yf/published-shared-load-20261122-01
CID=$(docker create --label owner=yuhao-published-shared-cpu --label run_id=published-shared-load-20261122-01 --network none --read-only --memory 4g --cpus 2 -e TORCH_DEVICE_BACKEND_AUTOLOAD=0 -e OMP_NUM_THREADS=1 -e PYTHONDONTWRITEBYTECODE=1 -v "$P:/task:rw" -v /root/syf/data_yf/yuhao_vllm_ascend_repro_yh/model:/model:ro -w /task --entrypoint python sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef /task/check_real.py)
[[ "$CID" =~ ^[a-f0-9]{64}$ ]]
printf '%s\n' "$CID" > "$P/cpu.cid"
trap 'docker stop -t 10 "$CID" >/dev/null; docker rm "$CID" >/dev/null' EXIT
docker inspect "$CID" > "$P/cpu.inspect.json"
docker start "$CID" >/dev/null
STATUS=$(timeout 120 docker wait "$CID")
docker logs "$CID" > "$P/stdout.txt" 2> "$P/stderr.txt"
printf '%s\n' "$STATUS"
[[ "$STATUS" == 0 ]]
