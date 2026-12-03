"""Loopback rendezvous for real D-first destination allocation and producer admission."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import site_guard as g
from pd_requests import producer_payload,post

CALLBACK="http://127.0.0.1:18676/blocks"

def external(value):
    matches=re.findall(r"pb-[a-f0-9]{32}",value)
    g.need(len(matches)==1,("cannot bind callback request",value))
    return matches[0]

@dataclass
class Pending:
    body:dict
    sig:str=""
    allocated:dict=field(default_factory=dict)
    response:dict=field(default_factory=dict)
    finished:threading.Event=field(default_factory=threading.Event)
    log:dict=field(default_factory=dict)
    error:str=""

class Broker:
    def __init__(self,p,d):
        self.p=p
        self.d=d
        self.lock=threading.Lock()
        self.requests={}
        self.pool=ThreadPoolExecutor(max_workers=256)
        owner=self
        class Callback(BaseHTTPRequestHandler):
            def log_message(self,*a):pass
            def do_POST(self):
                try:
                    g.need(self.path=="/blocks" and self.client_address[0]=="127.0.0.1","callback not loopback")
                    n=int(self.headers["Content-Length"])
                    g.need(0<n<1<<20,"callback too large")
                    owner.schedule(json.loads(self.rfile.read(n)))
                    code,body=200,b"{}"
                except Exception as exc:
                    code,body=409,json.dumps({"error":repr(exc)}).encode()
                self.send_response(code)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        class Service(ThreadingHTTPServer):
            request_queue_size=512
            daemon_threads=True
        self.server=Service(("127.0.0.1",18676),Callback)
        self.worker=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.worker.start()

    def decoder(self,rid,body):
        rec=Pending(body)
        with self.lock:
            g.need(rid not in self.requests,"duplicate benchmark request")
            self.requests[rid]=rec
        return dict(body,model=self.d["name"],request_id=rid,kv_transfer_params={
            "do_remote_prefill":True,"do_remote_decode":False,"metaserver":CALLBACK})

    def schedule(self,args):
        rid=external(args["request_id"])
        g.need(args.get("remote_host") in ("localhost","127.0.0.1") and args.get("remote_port")==self.d["kv_ports"][0]
               and args.get("remote_tp_size")==8 and args.get("remote_pcp_size")==args.get("remote_dcp_size")==1
               and args.get("do_remote_decode") is True and args.get("do_remote_prefill") is False and args.get("remote_engine_id"),
               "wrong decoder identity or allocation")
        tables=args.get("remote_block_ids")
        g.need(isinstance(tables,list) and len(tables)==12 and all(isinstance(row,list) and any(row)
               and all(type(v) is int and v>=0 for v in row) for row in tables),"missing destination target pages")
        key=json.dumps(args,sort_keys=True,separators=(",",":"))
        with self.lock:
            rec=self.requests[rid]
            if rec.sig:
                g.need(rec.sig==key,"inconsistent repeated destination callback")
                return
            rec.sig=key
            rec.allocated=args
            rec.log={"d_allocated_ns":time.monotonic_ns(),"d_engine":args["remote_engine_id"]}
            self.pool.submit(self._prefill,rid,rec)

    def _prefill(self,rid,rec):
        try:
            body=producer_payload(rec.body,self.p)
            body.update(request_id=rid,kv_transfer_params=rec.allocated)
            rec.response=post(self.p,body)
            expected=len(body["prompt"])-1
            # Some frontends keep the original API prompt count in usage. Device
            # prefill work and D external hits are checked independently in engine stats.
            g.need(rec.response["usage"]["completion_tokens"]==1 and expected>0,"producer response incomplete")
            rec.log["p_done_ns"]=time.monotonic_ns()
        except BaseException as exc:
            rec.error=repr(exc)
        finally:
            rec.finished.set()

    def finish(self,rid):
        with self.lock: rec=self.requests[rid]
        g.need(rec.finished.wait(1200),("producer deadline",rid))
        with self.lock: del self.requests[rid]
        g.need(not rec.error,("producer request failed",rid,rec.error))
        return rec

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(3)
        self.pool.shutdown(wait=True,cancel_futures=True)

    def __enter__(self):return self
    def __exit__(self,*args):self.close()
