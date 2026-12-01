# Shared W8A8 isolated retry

Executed using new remote 0700 directory `/root/syf/data_yf/shared-w8-probe-retry-20261122-01`. Historical attempt untouched. Full original inspect/logs/metrics remain remote only.

## Preflight and safety

- Reviewed execute.py/check_versions.py; local `python3 -m py_compile` passed. Before outage, streamed check_versions.py into original container via `docker exec -i FULL_CID python -`: printed `2.10.0+cpu 2.10.0.post4`, assertions passed, no device initialization requested.
- New task files match local SHA256 (final-whitelist.txt). Original probe and oracle unchanged.
- Original full CID, image, labels, running state, /v1/models identity and zero running/waiting metrics verified before stop. Fresh npu-smi recorded; physical NPUs4–7 map dies8–15. Free processes confirmed after stop and after probe cleanup.
- Launcher maps only die8 and management devices, driver read-only, network none, read-only root, task-only RW bind. No privileged/sudo, no cap-drop ALL. CANN environment sourced from `/usr/local/Ascend/ascend-toolkit/set_env.sh`.
- Probe timeout 900 seconds; completed normally with exit 0. Exact own full CID explicitly stopped and retained. Final whitelist confirms exited.
- Original configuration comparison passed with only Mounts sorted by Destination; Cmd and all other ordered arrays preserved. No further normalization needed.

## Numerical findings

18 cases recorded in probe.json; **not 18 passes**:

- `fp32`: 9/9 exact matches, maxabs 0, finite output and unchanged input across three shapes and power2/nonuniform/zeros cases.
- `bits_int64`: 9/9 rejected by aclnnQuantMatmulV5, error 161002 / EZ0020. Scale interpreted as DT_UINT64; supported scale dtypes reported DT_BFLOAT16/DT_FLOAT. Errors retained verbatim.
- passing_representations = [fp32]. Process exit 0 means at least one representation passed all its cases, not that both representations passed.
- torch 2.10.0+cpu / torch_npu 2.10.0.post4, exact requested image. This is a small synthetic ABI check only; real_weight_validation=false and model_quality_pass=null. No performance or full-model-quality claim.
- stderr retains npu-smi availability messages and CANN/driver padding allocation warning.

## Restoration

Original full CID `7c2a3c7bf7c32ac25239f414d0392ba10e5ae711082cd4ecdac20a5afd5f42db` restarted successfully. /health and /v1/models verified, one 8-token completion returned (summary.json). Final independent whitelist confirms original running and probe exited; final /health returned success. Completion is serving smoke only, not semantic quality validation.

Artifacts: probe.json, stdout.txt, stderr.txt, versions.txt, launcher-argv.json, probe.cid, summary.json, before/stopped/released/restored.npu.txt, final-whitelist.txt. No model source or old remote src modified.
