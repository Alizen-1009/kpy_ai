"""Build auditable overlays from the captured fixed-image source, leaving originals immutable."""
import ast
import difflib
from pathlib import Path
HERE=Path(__file__).resolve().parent
conn=HERE/'image/vllm-ascend/vllm_ascend/distributed/kv_transfer/kv_p2p/mooncake_hybrid_connector.py'
stats=HERE/'image/vllm/vllm/v1/metrics/stats.py'
def one(s,old,new):
    if s.count(old)!=1:raise ValueError(('source anchor',old[:90],s.count(old)))
    return s.replace(old,new)
def save(src,text,name):
    ast.parse(text)
    (HERE/name).write_text(text)
    (HERE/(name+'.diff')).write_text(''.join(difflib.unified_diff(src.read_text().splitlines(True),text.splitlines(True),fromfile='fixed-image/'+src.name,tofile='readonly-overlay/'+src.name)))
s=conn.read_text()
config_anchor='hasattr(self.vllm_config.model_config.hf_config, "compress_ratios")'
if s.count(config_anchor)!=3:raise ValueError('fixed-image compression model checks changed')
s=s.replace(config_anchor,'audit.compressed_model(self.vllm_config)')
s=one(s,'from mooncake.engine import TransferEngine','import bench_pd_audit as audit\nfrom mooncake.engine import TransferEngine')
s=one(s,'    ssm_sizes: tuple[int, int]\n    local_ip:', '    ssm_sizes: tuple[int, int]\n    target_slot_digests: list[str]\n    local_ip:')
s=one(s,'            block_lens=self.block_len_per_addr,','            block_lens=self.block_len_per_addr,\n            target_slot_digests=self.bench_slot_digests,')
s=one(s,'            self.kv_recv_thread.start()','            self.kv_recv_thread.bench_slot_digests=self.bench_slot_digests\n            self.kv_recv_thread.start()')
s=one(s,'local_block_ids = blocks.get_unhashed_block_ids_all_groups() if num_external_tokens > 0 else []',
      'local_block_ids = audit.destination_tables(self,request,blocks,num_external_tokens)')
s=one(s,'''            if not isinstance(self.kv_cache_specs[i], MambaSpec) and len(cur_local_block_ids) < len(
                cur_remote_block_ids
            ):
                cur_remote_block_ids = cur_remote_block_ids[-len(cur_local_block_ids) :]''',
      '            cur_remote_block_ids,cur_local_block_ids=audit.align_pages(cur_remote_block_ids,cur_local_block_ids)')
s=one(s,'        global_te.register_buffer(ptrs, lengths)','        audit.registration(self,ptrs,lengths)\n        global_te.register_buffer(ptrs, lengths)')
s=one(s,'        computed_block_lens = [len(block_id_list)', '        audit.source_contract(request,computed_block_ids)\n        computed_block_lens = [len(block_id_list)')
s=one(s,'        num_local_blocks = sum(len(group_block_ids) for group_block_ids in local_block_ids)',
      '        remote_block_ids = audit.check_pair(self,remote_request_id,local_block_ids,remote_block_ids)\n'
      '        num_local_blocks = sum(len(group_block_ids) for group_block_ids in local_block_ids)')
s=one(s,'        for i in range(self.hma_group_size):\n            if not remote_block_ids[i]',
      '        src_groups=[[] for _ in range(12)]\n        dst_groups=[[] for _ in range(12)]\n'
      '        byte_counts=[0]*12\n        for i in range(self.hma_group_size):\n            if not remote_block_ids[i]')
s=one(s,'            grouped_remote_block_ids, grouped_local_block_ids = group_concurrent_contiguous(\n                cur_remote_block_ids, cur_local_block_ids',
      '            if len(cur_remote_block_ids)!=len(cur_local_block_ids) or i>=12: raise RuntimeError("target block count mismatch")\n'
      '            src_groups[i]=list(cur_remote_block_ids)\n            dst_groups[i]=list(cur_local_block_ids)\n'
      '            if any(x < 0 or x >= self.kv_cache_config.num_blocks for x in cur_local_block_ids): raise RuntimeError("local block range")\n'
      '            limit=self._bench_remote_blocks[(remote_engine_id,remote_handshake_port)]\n'
      '            if any(x < 0 or x >= limit for x in cur_remote_block_ids): raise RuntimeError("remote block range")\n'
      '            grouped_remote_block_ids, grouped_local_block_ids = group_concurrent_contiguous(\n                cur_remote_block_ids, cur_local_block_ids')
s=one(s,'                    length_list.append(length)\n\n        ret = self.engine.batch_transfer_sync_read',
      '                    length_list.append(length)\n                    byte_counts[i]+=length\n\n'
      '        if remote_handshake_port != int(os.environ["BENCH_P_KV_PORT"])+self.tp_rank: raise RuntimeError("unexpected P/D TP-rank mapping")\n'
      '        begin_sync=time.monotonic_ns()\n        ret = self.engine.batch_transfer_sync_read')
s=one(s,'        req_end_time = time.perf_counter()\n        req_transfer_elapsed = (req_end_time - req_start_time) * 1000\n        logger.info(\n            "KV cache transfer for request %s took %.2f ms. local_ip',
      '        audit.completed(self,req_meta,dst_groups,src_groups,byte_counts,begin_sync,time.monotonic_ns(),len(length_list))\n'
      '        req_end_time = time.perf_counter()\n        req_transfer_elapsed = (req_end_time - req_start_time) * 1000\n        logger.info(\n            "KV cache transfer for request %s took %.2f ms. local_ip')
s=one(s,'                self.kv_caches_base_addr[engine_id][remote_handshake_port] = agent_meta.kv_caches_base_addr',
      '                if list(agent_meta.block_lens)!=list(self.block_len_per_addr): raise ValueError("P/D page sizes differ")\n'
      '                if list(agent_meta.target_slot_digests)!=self.bench_slot_digests: raise ValueError("P/D target plane offsets or slot membership differ")\n'
      '                if not hasattr(self,"_bench_remote_blocks"): self._bench_remote_blocks={}\n'
      '                self._bench_remote_blocks[(engine_id,remote_handshake_port)]=agent_meta.num_blocks\n'
      '                self.kv_caches_base_addr[engine_id][remote_handshake_port] = agent_meta.kv_caches_base_addr')
# Prevent an unsuccessful transport from being reported as a finished receive.
transfer_call='        begin_sync=time.monotonic_ns()\n        ret = self.engine.batch_transfer_sync_read(session_id, src_list, dst_list, length_list)\n'
s=one(s,transfer_call+'        if ret < 0:',transfer_call+'        if ret != 0:')
s=one(s,'            logger.exception("Failed to transfer KV cache for request %s.", remote_request_id)\n        finally:',
      '            logger.exception("Failed to transfer KV cache for request %s.", remote_request_id)\n'
      '            self.bench_fatal=str(remote_request_id)\n            audit.record("failures",{"request":remote_request_id,"kind":"transfer failed"})\n'
      '            self.request_queue.task_done()\n            return\n        else:')
s=one(s,'        done_sending = (\n            self.kv_send_thread.get_and_clear_finished_requests',
      '        if getattr(self.kv_recv_thread,"bench_fatal",None): raise RuntimeError("required KV receive failed")\n'
      '        done_sending = (\n            self.kv_send_thread.get_and_clear_finished_requests')
s=one(s,'        for req_id, meta in metadata.requests.items():\n            logger.debug(', '        for req_id, meta in metadata.requests.items():\n            audit.prepare_draft(self,meta)\n            logger.debug(')
save(conn,s,'mooncake_hybrid_connector.py')
s=stats.read_text()
s=one(s,'                self.prompt_token_stats.update_from_output(output.prefill_stats)',
      '                import bench_pd_audit\n                bench_pd_audit.prefill(output)\n                self.prompt_token_stats.update_from_output(output.prefill_stats)')
s=one(s,'        self.finished_requests.append(finished_req)','        import bench_pd_audit\n        bench_pd_audit.finished(request_id,req_stats,finished_req)\n        self.finished_requests.append(finished_req)')
save(stats,s,'stats.py')
sched=HERE/'image/vllm/vllm/v1/core/sched/scheduler.py'
s=sched.read_text()
s=one(s,'            request.num_computed_tokens += num_scheduled_token\n            request.num_in_flight_tokens += num_scheduled_token',
      '            if request.num_computed_tokens < request.num_prompt_tokens and num_scheduled_token > 0:\n'
      '                import bench_pd_audit\n'
      '                bench_pd_audit.submitted_prompt(scheduler_output,request,num_scheduled_token)\n'
      '            request.num_computed_tokens += num_scheduled_token\n            request.num_in_flight_tokens += num_scheduled_token')
s=one(s,'        cudagraph_stats = model_runner_output.cudagraph_stats\n',
      '        cudagraph_stats = model_runner_output.cudagraph_stats\n'
      '        import bench_pd_audit\n        bench_pd_audit.confirmed_prompt(scheduler_output,model_runner_output)\n')
save(sched,s,'scheduler.py')
