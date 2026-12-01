from pathlib import Path
p=Path(__file__).parent
s=(p.parent/'shared-w8-probe-retry/execute.py').read_text()
s=s.replace("RUN=P.name","RUN=P.name\nOLD='/root/syf/data_yf/yuhao_deepinfer_910c_yh'\nHF='/root/yuhao/DeepSeek-V4.1-Flash-1017-HF'\nARCH='/root/syf/data_yf/DeepSeek-V4.1-Flash-1017-original_yf'")
s=s.replace("'-w','/task'","'-v',str(P/'DeepInfer')+':/src:ro','-v',OLD+':'+OLD+':ro','-v',HF+':'+HF+':ro','-v',ARCH+':'+ARCH+':ro','-e','PYTHONPATH=/src','-e','DEEPINFER_ACCELERATOR=ascend','-e','TORCH_DEVICE_BACKEND_AUTOLOAD=0','-e','ASCEND_RT_VISIBLE_DEVICES=0','-e','DEEPINFER_NATIVE_SHARED=w8a8','-e','DEEPINFER_SHARED_ORACLE=cpu-w8','-e','OMP_NUM_THREADS=1','-w','/task'")
s=s.replace('python /task/check_versions.py > /task/versions.txt && exec python /task/probe_shared_w8a8.py --report /task/probe.json','python /task/preflight.py > /task/versions.txt && exec python /src/scripts/ascend910c/benchmark_w4a8_real_ffn.py --host-die 8 --snapshot '+ '/root/syf/data_yf/yuhao_deepinfer_910c_yh/reports_yh/stage5_full_8_15_20261119T202949060872566_yh/rank0_replay_tensors_yh.pt'+' --root /root/yuhao/DeepSeek-V4.1-Flash-1017-HF --audited-headers /src/doc/evidence/ascend910c/official_checkpoint_headers_yh.json --report /task/npu.json')
s=s.replace('timeout=900','timeout=1800')
s=s.replace("  except Exception as e: summary['probe_cleanup_error']=str(e)","   cmd(['docker','rm',pc])\n  except Exception as e: summary['probe_cleanup_error']=str(e)")
(p/'execute.py').write_text(s)
compile(s,'execute.py','exec')
