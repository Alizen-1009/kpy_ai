"""Retain host-reported NUMA locality for each endpoint and upstream PCI node."""
import re
from pathlib import Path
import site_guard as g
g.volume()
marker=g.read(g.ROOT/'B-measurement-complete.json')
trial=marker['measurement_trial']
matrix=g.read(g.ROOT/trial/'pci-numa.json')
sys=Path('/sys')
def optional(p):
    try:return p.read_text().strip()
    except (OSError,UnicodeError):return None
devices={}
for die,base in matrix.items():
    entry=sys/'bus/pci/devices'/base['bus'].lower()
    path=entry.resolve(strict=True)
    g.need(optional(entry/'numa_node')==base['numa_node'] and optional(entry/'local_cpulist')==base['local_cpulist'],
           ('PCI NUMA identification drift',die,entry))
    chain=[]
    for d in (path,*path.parents):
        if d==sys/'devices':break
        fields={k:optional(d/k) for k in ('numa_node','local_cpulist','cpulistaffinity','node','uevent')}
        if fields['uevent']:
            fields['uevent']=[line for line in fields['uevent'].splitlines() if line.startswith(('PCI_SLOT_NAME=','DRIVER=','MODALIAS='))]
        firmware=d/'firmware_node'
        chain.append(dict(path=str(d),kernel=fields,firmware_path=optional(firmware/'path'),
                          firmware_numa=optional(firmware/'numa_node')))
    devices[die]=dict(bdf=base['bus'],chain=chain)
nodes={}
for d in sorted((sys/'devices/system/node').glob('node[0-9]*')):
    if re.fullmatch(r'node\d+',d.name):
        nodes[d.name]=dict(cpus=optional(d/'cpulist'),distances=optional(d/'distance'))
g.save(g.ROOT/'pci-ancestry.json',dict(utc=g.now(),benchmark_topology_trial=trial,nodes=nodes,dies=devices))
