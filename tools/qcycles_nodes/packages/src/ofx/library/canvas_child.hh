// SPDX-License-Identifier: GPL-3.0-or-later
// The child is single-threaded. Suspend in the existing OFX instance until
// the worker receives a matching FillOutput. No replay of instance changes,
// no rendering before admission and no borrowed SDK image handles.
static Mailbox*childSlot=nullptr;
static HANDLE childReady=nullptr,childDone=nullptr;
static uint32_t serial=0;
static Payload *pendingInput=nullptr,*pendingResult=nullptr;
static float* acceptCanvas(const PixelBox&b){
 if(!pendingInput||pendingResult||!b.valid()||serial>=128)throw 78;
 auto&q=*pendingInput;
 const size_t bytes=b.area()*16;
 if(sizeof(Payload)+q.inputs*4ull+bytes+guardFloats*4>maxTransfer)throw 78;
 q.output=b;q.pid=GetCurrentProcessId();q.done=stamp;
 childSlot->response=serial;childSlot->status=0;
 InterlockedExchange(&childSlot->state,0);
 if(!SetEvent(childDone)||WaitForSingleObject(childReady,15000)!=WAIT_OBJECT_0||
    childSlot->state!=1||childSlot->request!=++serial)throw 78;
 HANDLE transfer=(HANDLE)childSlot->transfer;
 pendingResult=static_cast<Payload*>(MapViewOfFile(transfer,FILE_MAP_WRITE,0,0,
                                                 sizeof(Payload)+bytes+guardFloats*4));
 CloseHandle(transfer);
 if(!pendingResult||pendingResult->magic!=stamp||pendingResult->which!=q.which||
    pendingResult->purpose!=2||memcmp(&pendingResult->output,&b,sizeof(b)))throw 78;
 float*result=reinterpret_cast<float*>(pendingResult+1);
 if(!guardIntact(result+bytes/4))throw 22;
 return result;
}
