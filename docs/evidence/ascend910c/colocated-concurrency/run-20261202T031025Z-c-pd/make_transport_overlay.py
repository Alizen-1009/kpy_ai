"""Record return codes of actual NPU transport initialization and memory registration."""
import ast,difflib
from pathlib import Path
folder=Path(__file__).resolve().parent
src=folder/'fixed-mooncake-transfer-engine.py'
s=src.read_text()
s=s.replace('import threading','import threading\nfrom bench_pd_audit import transport_event')
for call,event,fields in [
    ('self.transfer_engine.initialize(hostname, "P2PHANDSHAKE", "ascend", device_name)','initialize',
     'hostname=hostname,handshake="P2PHANDSHAKE",protocol="ascend",device_name=device_name'),
    ('self.transfer_engine.register_memory(ptr, size)','register','buffer_bytes=size'),
]:
    needle='ret_value = '+call
    if s.count(needle)!=1:raise ValueError(needle)
    line=next(line for line in s.splitlines() if needle in line)
    indent=line[:line.index('ret_value')]
    s=s.replace(line,line+'\n'+indent+f'transport_event("{event}",ret_value,{fields})')
ast.parse(s)
dest=folder/'mooncake_transfer_engine.py'
dest.write_text(s)
(folder/'mooncake_transfer_engine.py.diff').write_text(''.join(difflib.unified_diff(
    src.read_text().splitlines(True),s.splitlines(True),fromfile='fixed-image/'+dest.name,tofile='readonly-overlay/'+dest.name)))
