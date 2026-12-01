#!/usr/bin/env bash
# Run on the benchmark host only, after deployment sign-off. Does not start/stop engines.
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")"
[[ $# -eq 3 ]] || { echo 'Usage: run_colocated_stage.sh A|B check|pilot|measure NEW_OUTPUT_DIR' >&2; exit 2; }
layout=$1; stage=$2; out=$3
case "$layout" in A) ports=(18561); models=(colocated-a);; B) ports=(18561 18562); models=(colocated-a colocated-b);; *) exit 2;; esac
case "$stage" in check) cs=(1); flags=(--mode check);; pilot) cs=(32 128); flags=(--mode pilot --seconds 10);; measure) cs=(1 2 4 8 16 32 64 128 256); flags=(--mode measure --seconds 60 --round-timeout 3600 --request-timeout 1200 --drain-timeout 1200);; *) exit 2;; esac
# Fail if someone detached the data volume. Never write results to the root FS.
[[ $(findmnt -n -o UUID -T "$PWD") == 3200034b-d91e-41a7-955c-a8382e4dd1b8 && "$out" != */* && "$out" != .* && -n "$out" ]]
mkdir -- "$out" # exclusive
args=(); for i in "${!ports[@]}"; do
 url=http://127.0.0.1:${ports[i]}; args+=(--endpoint "$url" "${models[i]}");
 curl --noproxy '*' -fsS --max-time 10 "$url/v1/models" > "$out/models-$i.json"
 python3 -c 'import json,sys;assert [x["id"] for x in json.load(open(sys.argv[1]))["data"]]==[sys.argv[2]]' "$out/models-$i.json" "${models[i]}"
done
sampler() { while :; do date -u +%FT%TZ; grep -E '^(MemAvailable|Mlocked|Shmem):' /proc/meminfo; timeout 10 npu-smi info || echo NPU_SAMPLE_UNAVAILABLE; sleep 15; done; }
sampler > "$out/host-samples.log" 2>&1 & mon=$!
trap 'kill "$mon" 2>/dev/null || :; wait "$mon" 2>/dev/null || :' EXIT
for c in "${cs[@]}"; do
 printf '%s START %s C=%s\n' "$(date -u +%FT%TZ)" "$stage" "$c" >> "$out/status.txt"
 rc=0; python3 colocated_load.py "${args[@]}" "${flags[@]}" --corpus prompts.jsonl.gz -c "$c" --out "$out/C$c" > "$out/C$c.log" 2>&1 || rc=$?
 printf '%s EXIT %d C=%s\n' "$(date -u +%FT%TZ)" "$rc" "$c" >> "$out/status.txt"
 [[ $rc -eq 0 ]] || exit "$rc"
done
