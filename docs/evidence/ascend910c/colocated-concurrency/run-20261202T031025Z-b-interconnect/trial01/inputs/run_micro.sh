#!/usr/bin/env bash
set -eu
set -o pipefail
umask 077
cann=/usr/local/Ascend/cann-9.1.0
mkdir -p /work/cache /work/numba /work/triton
python3 -B /opt/hbm.py > /work/hbm.log 2>&1
g++ --version > /work/compiler-version.txt
g++ -std=c++17 -O2 -pthread -I"$cann/include" /opt/link_bench.cpp -L"$cann/lib64" -Wl,--no-as-needed -lhccl -lhcomm -lascendcl -o /work/link_bench
ldd /work/link_bench > /work/linked-libraries.txt
for family in intra same cross extra04 extra06; do
    /work/link_bench "$family" "/work/$family.csv" > "/work/$family.log" 2>&1
done
