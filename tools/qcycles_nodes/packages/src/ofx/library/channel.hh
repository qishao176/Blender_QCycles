// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <cstdint>
constexpr uint32_t stamp=0x514F4632;
constexpr uint32_t noImage=0xffffffffu;
constexpr uint64_t maxTransfer=1248ull*1024*1024;
struct Mailbox{
 volatile long state; // 0 idle, 1 leased for request, 2 shutting down
 uint32_t request,response,status;
 uint64_t transfer;
};
struct PixelBox {
 uint32_t w,h;
 int32_t x,y;
 bool valid()const{
   return w&&h&&w<=8192&&h<=8192&&uint64_t(w)*h<=2ull*3840*2160&&
          x>=-16777216&&x<=16777216&&y>=-16777216&&y<=16777216;
 }
 size_t area()const{return size_t(w)*h;}
};
struct alignas(16) Payload{
 PixelBox domains[128],output;
 uint32_t purpose;  // 0 standard, 1 negotiate and hold, 2 resume guarded fill
 char trace[160];
 uint32_t magic,which,w,h,inputs,curvePoints,outputStart,requested;
 uint32_t image[128];float control[512][4];
 uint32_t pid,done,count,identity,texIn,texOut;
 uint64_t ns;
 uint32_t reusedDevice;
 char renderer[128];
 float aux[32];
};
static_assert(sizeof(Payload)%16==0);
