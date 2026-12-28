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
struct alignas(16) Payload{
 uint32_t magic,which,w,h,inputs,curvePoints,outputStart,requested;
 uint32_t image[128];float control[512][4];
 uint32_t pid,done,count,identity,texIn,texOut;
 uint64_t ns;
 uint32_t reusedDevice;
 char renderer[128];
 float aux[32];
};
static_assert(sizeof(Payload)%16==0);
