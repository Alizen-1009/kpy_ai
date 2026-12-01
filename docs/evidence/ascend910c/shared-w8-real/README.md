# Real layer30 shared W8A8 / full FFN A/B

Executed in independent remote directory `/root/syf/data_yf/shared-w8-real-20261122-01`; original source and assets unchanged. Source archive SHA256 `886692339cb65bf0da833041b1f3e7a41a66d5cc9d594f89106bb5f1a0be8073`. Archive excludes .git, __pycache__, .pytest_cache, .venv, .pt and .safetensors; macOS AppleDouble metadata was ignored by preflight syntax scan.

Pinned image `sha256:1f2c08195c5b119aa9a107861fa2efa5d2b93b161f1ae91cb5358923a78cbcef`. No model implementation changes or oracle/threshold adjustments. Both DEEPINFER_NATIVE_SHARED=w8a8 and DEEPINFER_SHARED_ORACLE=cpu-w8 enabled. Source and old assets mounted read-only; independent task output/HOME/cache; network none, nonprivileged, only die8 and management devices mapped. No cap-drop ALL.

Before outage, no-device container syntax/import validation passed, including all check_official_moe_replay imports. Initial preflight issues (AppleDouble metadata and missing writable temporary directory) corrected in launcher/preflight only. Fixture and HF config exist; host free storage 143G. Version confirmed torch 2.10.0+cpu / torch_npu 2.10.0.post4.

Fresh original fullCID/image/owner/run_id/model identity and zero running/waiting gates passed. Original inspect/logs/metrics retained only in restricted remote directory. Original stopped by fullCID; physical NPUs4–7 free before experiment and after cleanup. Timeout 1800 seconds; exit 0. Own fullCID stopped and removed. Original configuration equality verified and service restored; health/models and an 8-token completion succeeded. final-check.txt independently records running state, health, source hashes and expected missing own container.

## Results

- Shared validation: all checks pass; both real GEMMs exactly match CPU oracle.
- Routed W4: 12/12 GEMMs exact under pinned 2.10 environment; activation checks pass.
- FP4 replay hash equals captured replay hash, before timing.
- Three alternating A/B pairs, symmetric warmup; includes dynamic quantization and synchronization, excludes weight preparation.
- Full FFN wall times: original shared 2257.956 / 2270.966 / 2263.965 ms; native shared 1.573 / 1.535 / 1.619 ms. This compares a slow original reference shared path to a native quantized path, not production-model throughput.
- Shared original vs native relative L2: 0.0531774.
- Full FFN fixed routed-W4 original vs native shared relative L2: 0.0252609.
- Full FFN FP4 reference vs native shared + routed W4 relative L2: 0.304851.
- quality_pass remains null: prototype kernel validation and bounded single-input timing, not model quality acceptance.

Raw reports/output, launcher argv, versions, full CID, restoration summary and NPU snapshots are alongside this file. Derived tensor artifacts remain remote; no weights or secrets copied into local evidence.
