// SPDX-License-Identifier: GPL-3.0-or-later
// The SDK worker never loads an effect. The bounded warm pool uses isolated
// processes, each bound to a single effect/version. Each request gets a
// freshly duplicated handle and child view. A successful GPU request may
// retain the worker section briefly for the same effect and exact size.
struct PrivateJob {
 HANDLE mapping=nullptr;
 Payload *p=nullptr;
 size_t bytes=0;
 PrivateJob()=default;
 PrivateJob(const PrivateJob&)=delete;
 PrivateJob& operator=(const PrivateJob&)=delete;
 ~PrivateJob(){clear();}
 void clear(){
  if(p)UnmapViewOfFile(p);
  if(mapping)CloseHandle(mapping);
  p=nullptr;mapping=nullptr;bytes=0;
 }
 void exchange(PrivateJob&other){
  swap(p,other.p);swap(mapping,other.mapping);swap(bytes,other.bytes);
 }
 bool make(size_t size){
  mapping=CreateFileMappingW(INVALID_HANDLE_VALUE,nullptr,PAGE_READWRITE,0,DWORD(size),nullptr);
  if(mapping)p=(Payload*)MapViewOfFile(mapping,FILE_MAP_WRITE,0,0,size);
  if(p)bytes=size;
  return p!=nullptr;
 }
};
// A timer owns the spare only while the SDK thread is idle with respect
// to this Runner. Cancel and join before touching it on the SDK thread.
// The live job is never in the timer's reach. Nothing is cached on errors.
struct SpareSection {
 PrivateJob spare;
 PTP_TIMER timer=nullptr;
 static constexpr size_t cap=256ull<<20;
 static void CALLBACK expire(PTP_CALLBACK_INSTANCE,void*self,PTP_TIMER){
  static_cast<SpareSection*>(self)->spare.clear();
 }
 void join(){
  if(timer){SetThreadpoolTimer(timer,nullptr,0,0);WaitForThreadpoolTimerCallbacks(timer,TRUE);}
 }
 void drop(){join();spare.clear();}
 ~SpareSection(){drop();if(timer)CloseThreadpoolTimer(timer);}
 bool take(PrivateJob&j,size_t size){
  join();
  if(!spare.p||spare.bytes!=size){spare.clear();return false;}
  spare.exchange(j);
  // No stale metadata. The caller rewrites every sample, curve, guard and
  // candidate output element before it hands the mapping to the child.
  memset(j.p,0,sizeof(Payload));
  return true;
 }
 void keep(PrivateJob&j){
  if(!timer)timer=CreateThreadpoolTimer(expire,this,nullptr);
  if(!timer)return;
  join();spare.clear();spare.exchange(j);
  LARGE_INTEGER due{};due.QuadPart=-60000000LL;
  FILETIME t{due.LowPart,DWORD(due.HighPart)};
  SetThreadpoolTimer(timer,&t,0,0);
 }
};
struct Runner {
 SpareSection spare;
 HANDLE process=nullptr,box=nullptr,ready=nullptr,done=nullptr;
 Mailbox* slot=nullptr;
 DWORD pid=0;
 uint32_t serial=0,effect=noImage;
 bool rgb=false;
 ~Runner(){reset();}
 void reset(){
  spare.drop();
  if(process){
    if(WaitForSingleObject(process,0)!=WAIT_OBJECT_0){
      if(slot&&InterlockedCompareExchange(&slot->state,2,0)==0)SetEvent(ready);
      if(WaitForSingleObject(process,750)!=WAIT_OBJECT_0){
        TerminateProcess(process,902);WaitForSingleObject(process,1000);
      }
    }
    CloseHandle(process);process=nullptr;
  }
  if(slot)UnmapViewOfFile(slot);
  slot=nullptr;
  for(auto h:{ready,done,box})if(h)CloseHandle(h);
  ready=done=box=nullptr;pid=0;serial=0;effect=noImage;
 }
 bool launch(){
  SECURITY_ATTRIBUTES sa{sizeof(sa),nullptr,TRUE};
  box=CreateFileMappingW(INVALID_HANDLE_VALUE,&sa,PAGE_READWRITE,0,sizeof(Mailbox),nullptr);
  ready=CreateEventW(&sa,FALSE,FALSE,nullptr);done=CreateEventW(&sa,FALSE,FALSE,nullptr);
  if(!box||!ready||!done)return false;
  slot=(Mailbox*)MapViewOfFile(box,FILE_MAP_WRITE,0,0,sizeof(Mailbox));if(!slot)return false;
  HANDLE inherit[]{box,ready,done};
  SIZE_T size=0;
  InitializeProcThreadAttributeList(nullptr,1,0,&size);
  vector<unsigned char> memory(size);
  STARTUPINFOEXW si{};si.StartupInfo.cb=sizeof(si);
  si.lpAttributeList=(LPPROC_THREAD_ATTRIBUTE_LIST)memory.data();
  if(!InitializeProcThreadAttributeList(si.lpAttributeList,1,0,&size))return false;
  PROCESS_INFORMATION pi{};
  wstring cmd=L"ofx_child.exe";
  for(auto h:inherit)cmd+=L" "+to_wstring((uintptr_t)h);
  BOOL ok=UpdateProcThreadAttribute(si.lpAttributeList,0,PROC_THREAD_ATTRIBUTE_HANDLE_LIST,inherit,sizeof(inherit),nullptr,nullptr)
    &&CreateProcessW(L".\\ofx_child.exe",cmd.data(),nullptr,nullptr,TRUE,EXTENDED_STARTUPINFO_PRESENT|CREATE_NO_WINDOW,nullptr,nullptr,&si.StartupInfo,&pi);
  DeleteProcThreadAttributeList(si.lpAttributeList);
  if(!ok)return false;
  process=pi.hProcess;pid=pi.dwProcessId;CloseHandle(pi.hThread);return true;
 }
 DWORD execute(PrivateJob&job,DWORD& childId,bool useRGB,bool resume=false){
  // Fill must continue the same paused instance, never a replacement process.
  if(resume&&(!process||!slot||effect!=job.p->which||serial>=128||
             rgb!=useRGB||WaitForSingleObject(process,0)!=WAIT_TIMEOUT))return 903;
  auto id=job.p->which;
  if(process&&(effect!=id||serial>=128||rgb!=useRGB||WaitForSingleObject(process,0)!=WAIT_TIMEOUT))reset();
  if(slot&&InterlockedCompareExchange(&slot->state,1,0)!=0)reset();
  if(!process){
   if(resume)return 903;
   if(!launch()){reset();return 901;}
   effect=id;rgb=useRGB;
   if(InterlockedCompareExchange(&slot->state,1,0)!=0){reset();return 903;}
  }
  HANDLE transfer=nullptr;
  if(!DuplicateHandle(GetCurrentProcess(),job.mapping,process,&transfer,0,FALSE,DUPLICATE_SAME_ACCESS)){
    reset();return 903;}
  childId=pid;
  slot->transfer=(uintptr_t)transfer;slot->request=++serial;slot->status=903;slot->response=0;
  if(!SetEvent(ready)){reset();return 903;}
  HANDLE wait[]{done,process};
  DWORD outcome=WaitForMultipleObjects(2,wait,FALSE,60000);
  if(outcome==WAIT_OBJECT_0&&slot->response==serial&&slot->state==0){
    DWORD code=slot->status;
    if(code)reset();
    return code;
  }
  DWORD code=903;
  if(outcome==WAIT_OBJECT_0+1){GetExitCodeProcess(process,&code);if(!code)code=903;}
  if(outcome==WAIT_TIMEOUT){code=902;TerminateProcess(process,902);}
  reset();return code;
 }
};
// SDK requests are serial. Keep at most 4 workers attached, including at
// most 3 GPU contexts. Large multi-frame jobs evict siblings first. No two
// effects or APIs share an address space, even when bundled in one file.
struct RunnerPool {
 struct Member{
  Runner runner;
  bool gpu=false;
  uint64_t used=0;
 };
 Member members[4];
 uint64_t tick=0;
 Runner& get(uint32_t id,bool gpu,size_t bytes){
   Member *found=nullptr,*idle=nullptr,*oldest=nullptr,*oldGPU=nullptr;
   unsigned ngpu=0;
   for(auto&m:members){
    auto&r=m.runner;
    if(r.process&&(WaitForSingleObject(r.process,0)!=WAIT_TIMEOUT||
         (r.effect!=id&&bytes>512ull*1024*1024)))r.reset();
    if(!r.process){if(!idle)idle=&m;continue;}
    if(r.effect==id)found=&m;
    if(!oldest||m.used<oldest->used)oldest=&m;
    if(m.gpu){
     ++ngpu;
     if(!oldGPU||m.used<oldGPU->used)oldGPU=&m;
    }
   }
   auto*target=found?found:gpu&&ngpu>=3?oldGPU:idle?idle:oldest;
   if(target->runner.process&&(target->runner.effect!=id||target->runner.serial>=128))target->runner.reset();
   target->used=++tick;target->gpu=gpu;
   return target->runner;
 }
};
static RunnerPool pool;
