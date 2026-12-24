// SPDX-License-Identifier: MPL-2.0
#include <RAM64.h>
#include <RAM64History.h>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <random>
#include <vector>

int main() {
    RAM64Pool<4096> bank;
    assert(bank.capacity()==65536 && bank.used()==1024);
    ram64_handle_t h=bank.allocate(bank.capacity());
    assert(h && !bank.allocate(1) && bank.available()==0);
    uint8_t data[128], check[128];
    for (uint32_t i=0;i<512;i++) {
        for (unsigned j=0;j<128;j++) data[j]=uint8_t(i>>((j&1)*8));
        assert(bank.write(h,i*128,data,128));
    }
    for (uint32_t i=0;i<512;i++) {
        assert(bank.read(h,i*128,check,128));
        for (unsigned j=0;j<128;j++) assert(check[j]==uint8_t(i>>((j&1)*8)));
    }
    assert(!bank.read(h,65535,data,2) && !bank.write(h,UINT32_MAX,data,1));
    assert(bank.release(h) && !bank.release(h) && bank.available()==65536);

    RAM64Pool<512> small;
    auto a=small.allocate(1), b=small.allocate(1063), c=small.allocate(8);
    assert(a && b && c && !small.read(a,1,data,1) && !small.read(b,1063,data,1));
    assert(!small.write(a,0,data,2) && !small.write(b+1,0,data,1));
    assert(small.write(c,0,"sentinel",8));
    std::vector<uint8_t> expected(1063), got(1063), edit(1063);
    std::mt19937 rng(913);
    int rejected=0, success=0;
    for (int i=0;i<3000;i++) {
        unsigned off=rng()%expected.size(), n=1+rng()%(expected.size()-off);
        for (unsigned j=0;j<n;j++) edit[j]=(i%3==0 ? rng() : i%3==1 ? 0 : 57);
        if (small.write(b,off,edit.data(),n)) {
            memcpy(expected.data()+off,edit.data(),n);
            ++success;
        } else ++rejected;
        assert(small.read(b,0,got.data(),got.size()) && got==expected);
        assert(small.read(c,0,check,8) && !memcmp(check,"sentinel",8));
        assert(small.used()<=512);
    }
    assert(rejected && success && small.release(b));
    assert(small.read(c,0,check,8) && !memcmp(check,"sentinel",8));
    assert(small.allocate(1063)==b && small.read(b,0,got.data(),got.size()));
    for (auto x:got) assert(!x);
    auto p=small.get();
    auto before=small.used();
    auto x=(uint8_t *)ram64_calloc(p,10,3);
    auto y=ram64_malloc(p,50);
    assert(x && y && !ram64_calloc(p,SIZE_MAX,3));
    for (int i=0;i<30;i++) assert(!x[i]);
    memset(x,99,30);
    assert(!ram64_realloc(p,x,SIZE_MAX) && x[0]==99);
    x=(uint8_t *)ram64_realloc(p,x,80);
    assert(x && x[29]==99);
    ram64_release(p,y);
    assert(ram64_malloc(p,50)==y);
    ram64_release(p,x);
    ram64_release(p,y);
    assert(small.used()==before);
    {
        RAM64Pool<256> events;
        RAM64History<32> ring;
        assert(ring.begin(events.get(),128));
        for (int j=0;j<256;j++) {
            for (int k=0;k<32;k++) data[k]=rng();
            assert(ring.push(data) && ring.read(0,check) && !memcmp(check,data,32));
        }
        assert(ring.count()<128 && !ring.read(ring.count(),check));
    }
    {
        RAM64Pool<256> logs;
        RAM64History<1> ring;
        assert(ring.begin(logs.get(),8));
        for (uint8_t i=0;i<20;i++) assert(ring.push(&i));
        assert(ring.count()==8);
        for (uint8_t i=0;i<8;i++) assert(ring.read(i,data) && *data==19-i);
    }
    puts("PASS 64 KiB logical full readback, atomic writes, heap, bounds and history");
}
