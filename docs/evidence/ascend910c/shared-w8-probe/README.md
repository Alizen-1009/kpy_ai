# Shared W8 probe attempt

Remote isolated directory: `/root/syf/data_yf/shared-w8-probe-20261122T-new-01` (0700).
Original full inspect, logs and metrics remain remote only. Identity, owner/run_id, model and zero running/waiting requests verified before stop. NPU4–7 map to dies8–15; empty processes verified after stop and before restoration.

Result: launcher failed before running the numerical probe (exit 1). Nested shell/Python quoting removed version-string quotes, yielding SyntaxError. No probe.json and no 18-case numerical result. Probe source and oracle were not modified, no alternate devices attempted. Same image was verified read-only in original container: torch 2.10.0+cpu / torch_npu 2.10.0.post4; CANN initialization /usr/local/Ascend/ascend-toolkit/set_env.sh.

Probe container retained, explicitly stopped by full CID recorded in probe.cid. Network none, no privileged/sudo, die8 plus management devices only, read-only root and driver, new task bind only.

Automatic restoration gate initially reported config changed due to order-sensitive comparison of Docker inspect lists. Follow-up compared recursively normalized lists: Id/Image/Config/HostConfig/Mounts unchanged. Fresh empty-resource gate passed, original full CID restarted successfully. /health and /v1/models passed, short 8-token completion succeeded (not a semantic-quality test). `restore.json` supersedes initial summary.json RESTORE_FAILED field.

execute.py records the failed launcher verbatim and should NOT be rerun unchanged. No second outage/retry attempted. Model implementation and old remote src unchanged.
