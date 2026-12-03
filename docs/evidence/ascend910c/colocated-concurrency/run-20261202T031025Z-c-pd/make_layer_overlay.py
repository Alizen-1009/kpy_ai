"""Build the V4.1 layerwise connector and the actual after-attention event hook."""
import ast
import difflib
from pathlib import Path
ROOT=Path(__file__).resolve().parent
BASE=ROOT/"image/vllm-ascend/vllm_ascend"
source=BASE/"distributed/kv_transfer/kv_p2p/mooncake_layerwise_connector.py"
att=BASE/"attention/dsa_v41.py"

def change(s,old,new):
    if s.count(old)!=1:
        raise ValueError(("pinned source did not match", old[:110],s.count(old)))
    return s.replace(old,new)

def output(path, name, code):
    ast.parse(code)
    out=ROOT/name
    out.write_text(code)
    (ROOT/(name+".diff")).write_text("".join(difflib.unified_diff(
        path.read_text().splitlines(True),code.splitlines(True),
        fromfile="fixed-image/"+path.name,tofile="readonly-overlay/"+name)))

s=source.read_text()
s=change(s,"import msgspec","import bench_layer_transport as v41_layers\nimport msgspec")
s=change(s,"    block_size_scale: list[int]\n\n\nclass MooncakeAgentMetadata","    block_size_scale: list[int]\n    stride_bytes: list[int] = field(default_factory=list)\n    page_capacity: int = 0\n\n\nclass MooncakeAgentMetadata")
s=change(s,"        self.need_truncate = self._has_attn_mamba_hybrid_cache(kv_cache_config)",
           "        self.need_truncate = True  # The V4.1 state ring must represent exactly the first N-1 tokens.")
s=change(s,"            remote_block_ids = self._trim_hybrid_remote_block_ids(local_block_ids, len(request.prompt_token_ids))",
           "            remote_block_ids = v41_layers.live_tables(self.kv_cache_config.kv_cache_groups,local_block_ids,len(request.prompt_token_ids)-1)")
s=change(s,"        global_te.register_buffer(register_regions.ptrs, register_regions.lengths)",
           "        v41_layers.check_geometry(self,kv_caches,register_regions)\n        global_te.register_buffer(register_regions.ptrs, register_regions.lengths)")
a=s.index('        mtp_layer_name = ""')
b=s.index("        self._init_layerwise_reuse_state()",a)
s=s[:a]+'''        for name in sorted(self.target_names):
            self.index_to_name[v41_layers.layer_number(name)].append(name)
        v41_layers.require(set(self.index_to_name)==set(range(40)), "missing target layer")
        for names in self.index_to_name.values():
            names.sort()

'''+s[b:]
s=change(s,"            self.kv_send_layer_thread.start()",
           "            self.kv_send_layer_thread.bench_worker=self\n            self.kv_send_layer_thread.history={}\n            self.kv_send_layer_thread.start()")
s=change(s,"            self.kv_recv_layer_thread.start()",
           "            self.kv_recv_layer_thread.bench_receipts={}\n            self.kv_recv_layer_thread.bench_ack={}\n            self.kv_recv_layer_thread.start()")
a=s.index("        self.current_layer = 0\n",s.index("    def start_load_kv(self, metadata: MooncakeLayerwiseConnectorMetadata)"))
b=s.index("    def on_kv_cache_written",a)
s=s[:a]+"        v41_layers.prepare_step(self,metadata)\n\n"+s[b:]
s=change(s,"            try:\n                self.kv_send_layer_thread.send_queue.put(layer_send_task)",
           "            try:\n                layer_send_task.bench_submit_ns=time.monotonic_ns()\n                self.kv_send_layer_thread.send_queue.put(layer_send_task)")
a=s.index("        key = send_task.k_cache",s.index("    def _transfer_kv_cache(self, send_task: SendTask)"))
b=s.index("\n\nclass KVCacheRecvingLayerThread",a)
s=s[:a]+'''        v41_layers.transfer(self,send_task)
        return None
'''+s[b:]
s=change(s,"            error = str(e)\n            self.failed_reqs.update(send_task.send_request)",
           "            error = str(e)\n            self.bench_failed=error\n            v41_layers.audit.record('failures',{'stage':'layer transfer','layer':send_task.layer_idx,'error':repr(e)})\n            self.failed_reqs.update(send_task.send_request)")
s=change(s,"            encoded_data = msg_encoder.encode(\n                (send_msg_type, external_req_id, req_meta.trans_count[group_idx], side_channel_path)\n            )",
           '''            history=self.kv_send_layer_thread.history.pop(req_id,{})
            contract=history.get("contract")
            if trans_flag:
                v41_layers.require(contract and len(contract["layers"])==40,"missing completed layer contract")
            encoded_data=msg_encoder.encode((send_msg_type,external_req_id,req_meta.trans_count[group_idx],side_channel_path,contract))''')
s=change(s,"                        self.update_done_task(request_id, trans_count, side_channel_path)",
           '''                        receipt=msg[4]
                        v41_layers.require(receipt["rank"]==self.tp_rank and trans_count==1,"wrong sender")
                        with self.lock:
                            previous=self.bench_ack.get(request_id)
                            if previous is None:
                                self.bench_receipts[request_id]=receipt
                                self.bench_ack[request_id]=receipt["sync_end_ns"]
                            else:
                                v41_layers.require(previous==receipt["sync_end_ns"],"different duplicate receipt")
                        if previous is None:
                            self.update_done_task(request_id,trans_count,side_channel_path)''')
s=change(s,"        done_recving.update(self.virtual_request)",
           "        v41_layers.consumer_finished(self, done_recving)\n        done_recving.update(self.virtual_request)")
s=change(s,'    def wait_for_save(self):\n        """MooncakeLayerwiseConnector does not save explicitly."""\n        pass',
           '    def wait_for_save(self):\n        v41_layers.wait_for_data(self)')
s=change(s,'                self.metaserver_client.post(url, json=message)',
           '                v41_layers.require(url=="http://127.0.0.1:18676/blocks","wrong benchmark metaserver")\n                self.metaserver_client.post(url,json=message).raise_for_status()')
output(source,"mooncake_layerwise_connector.py",s)
s=change(att.read_text(),"    attn.v41_impl.forward(attn, None, hidden_states, output)",
         "    attn.v41_impl.forward(attn, None, hidden_states, output)\n    from bench_layer_transport import after_attention\n    after_attention(layer_name)")
output(att,"dsa_v41_layer_hook.py",s)
