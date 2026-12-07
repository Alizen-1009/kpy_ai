"""Loopback HTTP frontend for real P→D KV handoffs. Only D streams target output."""
import http.client
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

import site_guard as g
from engine_watch import get
from pd_requests import producer_payload,contract,post

def serve(folder,plabel,dlabel):
    out=Path(folder)
    p=get(plabel)[1]
    d=get(dlabel)[1]
    broker=None
    if d.get('transfer')=='layerwise':
        from layer_broker import Broker
        broker=Broker(p,d)
    lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.0'
        def log_message(self,*args): pass
        def reply(self,status,body,kind):
            self.send_response(status); self.send_header('Content-Type',kind); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
        def do_GET(self):
            try:
                if self.path=='/metrics':
                    self.reply(200,g.http(d['port'],'/metrics').encode(),'text/plain')
                elif self.path=='/health':
                    g.http(p['port'],'/health');g.http(d['port'],'/health');self.reply(200,b'','text/plain')
                elif self.path=='/v1/models':
                    m=json.loads(g.http(d['port'],'/v1/models'));m['data'][0]['id']='pd-bench';self.reply(200,json.dumps(m).encode(),'application/json')
                else:self.reply(404,b'','text/plain')
            except Exception as e:self.reply(502,str(e).encode(),'text/plain')
        def do_POST(self):
            if self.path!='/v1/completions':
                self.reply(404,b'','text/plain');return
            rid='pb-'+uuid.uuid4().hex
            timing={'rid':rid,'seq':int(self.headers['X-Bench-Seq']),'start_ns':time.monotonic_ns()}
            with lock:g.append(out/'frontend-admissions.jsonl',timing)
            conn=None; sent=False
            try:
                size=int(self.headers['Content-Length'])
                if not 0<size<2**22:raise ValueError('request length')
                body=json.loads(self.rfile.read(size))
                if body.get('model')!='pd-bench' or 'kv_transfer_params' in body: raise ValueError('unexpected request')
                body['request_id']=rid
                if broker is None:
                    res=post(p,producer_payload(body,p),timeout=1800)
                    params=contract(res.get('kv_transfer_params'),p)
                    timing.update(p_done_ns=time.monotonic_ns(),p_request=params['remote_request_id'],p_engine=params['remote_engine_id'])
                    payload=dict(body,model=d['name'],kv_transfer_params=params)
                else:
                    payload=broker.decoder(rid,body)
                conn=http.client.HTTPConnection('127.0.0.1',d['port'],timeout=1800)
                conn.request('POST','/v1/completions',json.dumps(payload),{'Content-Type':'application/json'})
                response=conn.getresponse()
                if response.status!=200: raise RuntimeError((response.status,response.read(1500)))
                self.send_response(200);self.send_header('Content-Type',response.getheader('Content-Type'));self.end_headers();sent=True
                for line in response:
                    self.wfile.write(line)
                    if line.strip() and 'first_response_ns' not in timing: timing['first_response_ns']=time.monotonic_ns()
                if broker is not None:timing.update(broker.finish(rid).log)
                timing['ok']=True
            except Exception as e:
                timing.update(ok=False,error=repr(e))
                if not sent: self.reply(502,json.dumps({'error':repr(e)}).encode(),'application/json')
            finally:
                if conn:conn.close()
                timing['end_ns']=time.monotonic_ns()
                with lock:g.append(out/'frontend.jsonl',timing)
    class Server(ThreadingHTTPServer):
        request_queue_size=1024
        daemon_threads=True
    try:
        with Server(('127.0.0.1',18675),Handler) as httpd:
            httpd.serve_forever()
    finally:
        if broker is not None:broker.close()
if __name__=='__main__':serve(*sys.argv[1:])
