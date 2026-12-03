// Host wall-clock completion latency and validated HCCL payload bytes on 910C.
// Each pair owns a two-rank communicator; concurrent tests use the same comms.
#include <acl/acl.h>
#include <hccl/hccl.h>
#include <pthread.h>
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <memory>
#include <string>
#include <thread>
#include <utility>
#include <vector>

using Clock = std::chrono::steady_clock;
constexpr size_t KiB = 1024, MiB = 1024 * KiB, capacity = 512 * MiB;
constexpr size_t pattern_size = 4 * MiB;
constexpr int warm = 3, repeats = 21;

static void check(int result, const char *operation, int line) {
    if (result != 0) {
        std::fprintf(stderr, "ERROR line=%d API=%s rc=%d\n", line, operation, result);
        std::fflush(nullptr);
        std::_Exit(2);
    }
}
#define CHECK(op) check((op), #op, __LINE__)
static int64_t ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();
}

struct Device {
    int die = -1;
    int logical = -1;
    void *src = nullptr, *dst = nullptr;
    aclrtStream stream = nullptr;
    std::vector<uint8_t> pattern;
};
struct Pair {
    int dies[2];
    HcclComm comms[2]{};
};
struct Rank {
    Device *dev;
    Pair *pair;
    int side;
    bool send, receive;
};
enum class Layout { Block, Pages, Stride };
static const char *name(Layout l) {
    return l == Layout::Block ? "block" : (l == Layout::Pages ? "chunk" : "stride8");
}
static uint8_t *offset(void *base, size_t bytes) { return static_cast<uint8_t *>(base) + bytes; }

static uint64_t marker(int sender, int rep, int edge) {
    return UINT64_C(0x0910C00000000000) | (uint64_t(sender)<<32) | (uint64_t(rep+1)<<8) | uint64_t(edge+1);
}

static void write_markers(Device &dev, size_t last, int rep) {
    for (int edge=0; edge<2; ++edge) {
        size_t pos=edge ? last : 0;
        uint64_t value=marker(dev.die,rep,edge);
        std::memcpy(dev.pattern.data()+pos,&value,sizeof(value));
        CHECK(aclrtMemcpy(offset(dev.src,pos),capacity-pos,&value,sizeof(value),ACL_MEMCPY_HOST_TO_DEVICE));
    }
}

static void verify_markers(Device &dev,int sender,size_t last,int rep) {
    for (int edge=0; edge<2; ++edge) {
        uint64_t value=0;
        CHECK(aclrtMemcpy(&value,sizeof(value),offset(dev.dst,edge ? last : 0),sizeof(value),ACL_MEMCPY_DEVICE_TO_HOST));
        if (value!=marker(sender,rep,edge)) {
            std::fprintf(stderr,"completion marker failed dst=%d source=%d iteration=%d edge=%d\n",dev.die,sender,rep,edge);
            std::_Exit(4);
        }
    }
}

static void init(Device &dev, int id, int logical) {
    dev.die = id;
    dev.logical = logical;
    CHECK(aclrtSetDevice(logical));
    CHECK(aclrtCreateStream(&dev.stream));
    CHECK(aclrtMalloc(&dev.src, capacity, ACL_MEM_MALLOC_HUGE_FIRST));
    CHECK(aclrtMalloc(&dev.dst, capacity, ACL_MEM_MALLOC_HUGE_FIRST));
    dev.pattern.resize(capacity);
    for (size_t j = 0; j < capacity; ++j)
        dev.pattern[j] = (31 * id + j * 7 + (j >> 8) + (j >> 14) + (j >> 20)) % 251;
    for (size_t k = 0; k < capacity; k += pattern_size)
        CHECK(aclrtMemcpy(offset(dev.src,k), capacity-k, dev.pattern.data()+k,pattern_size,ACL_MEMCPY_HOST_TO_DEVICE));
}

static void verify(const Rank &rank, const Device &sender, size_t chunk, size_t stride, size_t parts) {
    if (!rank.receive) return;
    CHECK(aclrtSetDevice(rank.dev->logical));
    std::vector<uint8_t> host(pattern_size);
    for (size_t i=0; i<parts; ++i) {
        size_t pos=i*stride, remain=chunk;
        while (remain) {
            auto n=std::min({remain,pattern_size,pattern_size-pos%pattern_size});
            CHECK(aclrtMemcpy(host.data(),host.size(),offset(rank.dev->dst,pos),n,ACL_MEMCPY_DEVICE_TO_HOST));
            if (std::memcmp(host.data(),sender.pattern.data()+pos,n)) {
                std::fprintf(stderr,"payload mismatch dst=%d pos=%zu len=%zu\n",rank.dev->die,pos,n); std::exit(4);
            }
            pos+=n; remain-=n;
        }
        if (stride>chunk && i+1<parts) {
            CHECK(aclrtMemcpy(host.data(),host.size(),offset(rank.dev->dst,i*stride+chunk),64,ACL_MEMCPY_DEVICE_TO_HOST));
            if (!std::all_of(host.begin(),host.begin()+64,[](uint8_t value){return value==254;})) {
                std::fprintf(stderr,"strided gap was overwritten\n"); std::exit(4);
            }
        }
    }
}

static void measure(const std::string &family, const std::vector<Pair*> &pairs, std::vector<Device> &devices,
                    int direction, Layout layout, size_t bytes, std::ofstream &raw) {
    const size_t chunk = layout==Layout::Block ? bytes : (layout==Layout::Stride ? bytes/8 :
        std::min(bytes,bytes<=MiB ? 16*KiB : (bytes<=16*MiB ? 256*KiB : 4*MiB)));
    size_t parts=bytes/chunk, stride=layout==Layout::Stride ? chunk*2 : chunk;
    std::vector<Rank> ranks;
    std::string ids;
    for (auto pair:pairs) {
        if (!ids.empty()) ids+='+';
        ids+=std::to_string(pair->dies[0])+"-"+std::to_string(pair->dies[1]);
        for (int side=0;side<2;++side) {
            auto &dev=devices[pair->dies[side]];
            bool send=direction==2 || side==direction, receive=direction==2 || side!=direction;
            ranks.push_back({&dev,pair,side,send,receive});
            if (receive) {
                CHECK(aclrtSetDevice(dev.logical));
                CHECK(aclrtMemset(dev.dst,capacity,254,(parts-1)*stride+chunk));
            }
        }
    }
    std::cout << "begin "<<family<<" "<<ids<<" dir="<<direction<<" bytes="<<bytes<<" layout="<<name(layout)<<std::endl;
    pthread_barrier_t barrier;
    CHECK(pthread_barrier_init(&barrier,nullptr,unsigned(ranks.size())));
    std::vector<std::vector<int64_t>> starts(warm+repeats,std::vector<int64_t>(ranks.size()));
    auto ends=starts;
    std::vector<std::thread> threads;
    for (size_t k=0;k<ranks.size();++k) threads.emplace_back([&,k]{
        Rank r=ranks[k];
        CHECK(aclrtSetDevice(r.dev->logical));
        auto peer=uint32_t(1-r.side);
        const size_t last_marker=(parts-1)*stride+chunk-sizeof(uint64_t);
        for (int rep=0;rep<warm+repeats;++rep) {
            if (r.send) write_markers(*r.dev,last_marker,rep);
            pthread_barrier_wait(&barrier);
            starts[rep][k]=ns();
            for (size_t part=0;part<parts;++part) {
                HcclSendRecvItem items[2]; unsigned n=0;
                if (r.send) items[n++]={HCCL_SEND,offset(r.dev->src,part*stride),chunk,HCCL_DATA_TYPE_UINT8,peer};
                if (r.receive) items[n++]={HCCL_RECV,offset(r.dev->dst,part*stride),chunk,HCCL_DATA_TYPE_UINT8,peer};
                CHECK(HcclBatchSendRecv(items,n,r.pair->comms[r.side],r.dev->stream));
            }
            CHECK(aclrtSynchronizeStreamWithTimeout(r.dev->stream,120000));
            ends[rep][k]=ns();
            if (r.receive) verify_markers(*r.dev,r.pair->dies[peer],last_marker,rep);
        }
    });
    for (auto &t:threads) t.join();
    CHECK(pthread_barrier_destroy(&barrier));
    for (const auto &r:ranks) verify(r,devices[r.pair->dies[1-r.side]],chunk,stride,parts);
    for (int rep=warm;rep<warm+repeats;++rep) {
        int64_t first=*std::min_element(starts[rep].begin(),starts[rep].end());
        int64_t last=*std::max_element(ends[rep].begin(),ends[rep].end());
        size_t completed=bytes*pairs.size()*(direction==2?2:1);
        for (size_t i=0;i<pairs.size();++i) {
            size_t k=2*i;
            raw<<family<<','<<ids<<','<<pairs.size()<<','<<direction<<','<<name(layout)<<','<<bytes<<','<<chunk<<','<<stride<<','<<parts
               <<','<<rep-warm+1<<','<<completed<<','<<first<<','<<last<<','<<pairs[i]->dies[0]<<','<<pairs[i]->dies[1]
               <<','<<starts[rep][k]<<','<<ends[rep][k]<<','<<starts[rep][k+1]<<','<<ends[rep][k+1]
               <<','<<2*sizeof(uint64_t)*(direction==2 ? 2 : 1)<<'\n';
        }
    }
    raw.flush();
}

int main(int argc,char **argv) {
    if (argc!=3) { std::cerr<<"usage: link_bench intra|same|cross|extra04|extra06 output.csv\n"; return 1; }
    const std::string family=argv[1];
    std::ifstream existing(argv[2]);
    if (existing.good()) return 1;
    std::ofstream raw(argv[2]);
    raw<<"family,pairs,n_pairs,direction,layout,bytes_per_dir,chunk,stride,parts,repeat,completed_bytes,first_ns,last_ns,die0,die1,start0_ns,end0_ns,start1_ns,end1_ns,verified_marker_bytes_per_pair\n";
    CHECK(aclInit(nullptr));
    uint32_t count=0; CHECK(aclrtGetDeviceCount(&count)); if (count!=16) return 3;
    std::vector<int> logical_for_die(count,-1);
    for (int logical=0;logical<int(count);++logical) {
        int physical=-1;
        CHECK(aclrtGetPhyDevIdByLogicDevId(logical,&physical));
        if (physical<0 || physical>=int(count) || logical_for_die[physical]>=0) return 3;
        logical_for_die[physical]=logical;
        std::cout<<"map logic="<<logical<<" physical="<<physical<<std::endl;
    }
    std::vector<Pair> pairs;
    if (family=="intra") for (int i=0;i<16;i+=2) pairs.push_back({{i,i+1}});
    else if (family=="same") for (int b=0;b<16;b+=4) for (int j=0;j<2;++j) pairs.push_back({{b+j,b+j+2}});
    else if (family=="cross") for (int i=0;i<8;++i) pairs.push_back({{i,i+8}});
    else if (family=="extra04") pairs.push_back({{0,4}});
    else if (family=="extra06") pairs.push_back({{0,6}});
    else return 1;
    std::vector<Device> devices(count);
    std::vector<Pair*> all;
    for (auto &p:pairs) {
        int32_t logical[2]={logical_for_die[p.dies[0]],logical_for_die[p.dies[1]]};
        init(devices[p.dies[0]],p.dies[0],logical[0]); init(devices[p.dies[1]],p.dies[1],logical[1]);
        CHECK(HcclCommInitAll(2,logical,p.comms)); all.push_back(&p);
    }
    std::vector<std::vector<Pair*>> cases;
    for (auto p:all) cases.push_back({p});
    if (all.size()>1) cases.push_back(all);
    for (const auto &set:cases)
        for (size_t bytes=64*KiB;bytes<=256*MiB;bytes*=4)
            for (int dir=0;dir<3;++dir)
                for (auto layout:{Layout::Block,Layout::Pages,Layout::Stride})
                    measure(family,set,devices,dir,layout,bytes,raw);
    for (auto &p:pairs) for (int i=0;i<2;++i) {
        auto &d=devices[p.dies[i]]; CHECK(aclrtSetDevice(d.logical)); CHECK(HcclCommDestroy(p.comms[i]));
        CHECK(aclrtDestroyStream(d.stream)); CHECK(aclrtFree(d.src)); CHECK(aclrtFree(d.dst));
    }
    // Process exit drops its contexts. This benchmark never resets a shared device.
    return 0;
}
