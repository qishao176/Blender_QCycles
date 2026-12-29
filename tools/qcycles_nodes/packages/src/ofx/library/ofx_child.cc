// SPDX-License-Identifier: GPL-3.0-or-later
#define QX_WORKER
#define WIN32_LEAN_AND_MEAN
#include "host.cpp"
#include <bcrypt.h>
#pragma comment(lib,"bcrypt.lib")
#include "bindings.hh"
#include "channel.hh"
#include "transfer.hh"
static HMODULE lib;
static bool loadPinned(const Binary& source){
 auto&bundle=source.path;auto pin=source.pin.data();
 if(lib)return true;
 HANDLE f=CreateFileW(bundle.c_str(),GENERIC_READ,FILE_SHARE_READ,nullptr,OPEN_EXISTING,0,nullptr);
 if(f==INVALID_HANDLE_VALUE)return false;
 BCRYPT_ALG_HANDLE alg=nullptr;BCRYPT_HASH_HANDLE sha=nullptr;
 unsigned char digest[32],buf[32768];DWORD bytes=0;
 bool ok=BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,nullptr,0)==0&&
         BCryptCreateHash(alg,&sha,nullptr,0,nullptr,0,0)==0;
 while(ok){
  if(!ReadFile(f,buf,sizeof(buf),&bytes,nullptr)){ok=false;break;}
  if(!bytes)break;
  ok=BCryptHashData(sha,buf,bytes,0)==0;
 }
 ok=ok&&BCryptFinishHash(sha,digest,32,0)==0&&memcmp(digest,pin,32)==0;
 if(sha)BCryptDestroyHash(sha);
 if(alg)BCryptCloseAlgorithmProvider(alg,0);
 if(ok)lib=LoadLibraryExW(bundle.c_str(),nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_SYSTEM32);
 CloseHandle(f);
 return lib!=nullptr;
}
static void process(const Binding& b){
 if(!loadPinned(binaries.at(b.bundle)))throw 82;
 auto count=(decltype(&OfxGetNumberOfPlugins))GetProcAddress(lib,"OfxGetNumberOfPlugins");
 auto get=(decltype(&OfxGetPlugin))GetProcAddress(lib,"OfxGetPlugin");
 auto set=(decltype(&OfxSetHost))GetProcAddress(lib,"OfxSetHost");
 static Props host;static OfxHost h={host.getHandle(),fetch};
 static bool ready=false;
 if(!ready){
  setup(host);host.i(kOfxImageEffectPropTemporalClipAccess,1);
  host.s(kOfxPropName,"org.qcycles.ofxloader");host.s(kOfxPropLabel,"QCycles OFX Loader");
  if(set&&set(&h))throw 84;
  ready=true;
 }
 if(!count||!get||count()<=b.index)throw 83;
 plugin=get(b.index);
 if(!plugin||!plugin->pluginApi||!plugin->pluginIdentifier||!plugin->mainEntry||!plugin->setHost||plugin->apiVersion!=1||strcmp(plugin->pluginApi,kOfxImageEffectPluginApi)||
    strcmp(plugin->pluginIdentifier,b.id.c_str())||plugin->pluginVersionMajor!=b.major||plugin->pluginVersionMinor!=b.minor)throw 83;
 plugin->setHost(&h);action(kOfxActionLoad);
 try{test(false);}catch(...){try{action(kOfxActionUnload);}catch(...){}throw;}
 action(kOfxActionUnload);
}

#include "canvas_child.hh"
static int service(Payload& q,float *pixels,size_t capacity){
 if(q.magic!=stamp||q.which>=bindings.size())return 2;
 nativeCanvas=bindings[q.which].canvas;
 if(q.purpose!=unsigned(nativeCanvas!=0))return 2;
 outputBox={q.w,q.h,0,0};
 if(!outputBox.valid()||(!nativeCanvas&&(q.w>3840||q.h>2160)))return 2;
 const auto&b=bindings[q.which];
 const auto&source=binaries.at(b.bundle);
 W=q.w;Y=q.h;N=W*Y*4;frame=b.frame;last=b.last;pattern="wire";save=false;passes=1;
 const uint64_t size=nativeCanvas?4ull*q.inputs:4ull*(uint64_t(q.outputStart)+N+guardFloats);
 if(nativeCanvas&&(q.curvePoints||q.outputStart||q.requested))return 11;
 if(size>capacity||size>maxTransfer||q.curvePoints>1024||(!nativeCanvas&&q.outputStart!=q.inputs+9ull*q.curvePoints))return 11;
 settings=b.values;glRequested=b.gpu==1;computeMode=b.gpu>1&&b.gpu<5?b.gpu:0;honorIdentity=b.identity;continuous=b.continuous;viewCount=b.views;
 int lane=0,preset=0,alphaPolicy=0;const float*matte=nullptr;
 bool press=!b.button.empty();
 for(size_t i=0;i<b.controls.size();i++){
   auto&c=b.controls[i];
   for(unsigned j=0;j<c.width;j++){
    unsigned component=c.offset+j;
    double x,axis=component?Y:W;
    if(c.wire){
      int32_t raw;
      memcpy(&raw,q.control[i],sizeof(raw));
      if(raw<c.lo[0]||raw>c.hi[0])return 3;
      x=raw;
    }else{
      x=q.control[i][j];
      if(!isfinite(x)||x<float(c.lo[j])||x>float(c.hi[j]))return 3;
    }
    switch(c.mode){
     case ViewIndex:renderView=(int)round(x);continue;
     case CurveLane:lane=(int)round(x);continue;
     case TextIndex:preset=(int)round(x);continue;
     case AtTime:last+=int(round(x))-frame;frame=int(round(x));continue;
     case Press:press=x>=.5;continue;
     case Fit:fitBounds=int(round(x));continue;
     case Rgb:rgbOutput=x>=.5;continue;
     case Layer:multiLayer=true;projectLayer=int(round(x));continue;
     case SampleX:sampleLocation=x;continue;
     case Encoding:encoding=unsigned(round(x));continue;
     case AlphaPolicy:alphaPolicy=int(round(x));continue;
     case Whole:x=round(x);break;
     case Ratio:x*=axis;break;
     case Delta:x+=c.ref[j]*axis;break;
    }
    settings.at(c.param).at(component)=x;
   }
 }
 if(!b.presets.empty())textValues=b.presets.at(preset);
 if(press)button=b.button;
 if(!b.curve.empty())response.import(b.curve,lane,pixels+q.inputs,q.curvePoints,b.xspan);
 if(frame<1||last<frame||renderView<0||renderView>=viewCount)return 3;
 size_t cursor=0;
 for(unsigned i=0;i<b.clips.size();i++){
   auto&c=b.clips[i];
   if(q.image[i]==noImage){if(c.required)throw 62;continue;}
   PixelBox box=nativeCanvas?q.domains[i]:PixelBox{q.w,q.h,0,0};
   if(!box.valid())return 11;
   size_t count=box.area()*c.width;
   if(q.image[i]!=cursor||cursor+count>q.inputs)return 11;
   double at=(c.absolute?1:frame)+c.dt;
   if(c.absolute){
     auto&end=fixedEnds[c.clip];if(end+1!=at)throw 21;end=at;
   }
   auto key=sampleKey(c.clip,at,c.view);
   if(!inputs.emplace(key,ImageRef{pixels+cursor,int(c.width),box}).second)return 11;
   cursor+=count;
 }
 if(cursor!=q.inputs)return 11;
 if(alphaPolicy){
   if(b.clips.size()!=1||b.clips.front().clip!="Source"||b.clips.front().width!=4||q.inputs!=N||alphaPolicy<1||alphaPolicy>2)return 11;
   auto key=sampleKey("Source",frame,0);auto& sourceImage=inputs.at(key);
   matte=sourceImage.data;
   if(alphaPolicy==2){
    auto&straight=owned[key];straight.resize(N);
    for(int j=0;j<N;j+=4){
      float a=matte[j+3];
      for(int k=0;k<3;k++){
        float x=a!=0?matte[j+k]/a:0.f;if(!isfinite(x))throw 90;
        straight[j+k]=x;
      }
      straight[j+3]=1;
    }
    sourceImage.data=straight.data();
   }
 }
 auto*result=pixels+q.outputStart;
 if(nativeCanvas){
   if(fitBounds||multiLayer||alphaPolicy||honorIdentity||b.gpu)return 11;
   pendingInput=&q;approveCanvas=acceptCanvas;
 }else{
   if(!fitBounds&&!multiLayer&&!rgbOutput&&!honorIdentity)directOutput=result;
   if(!guardIntact(result+N))return 11;
 }
 process(b);
 if(nativeCanvas){
   if(!pendingResult||!directWritten||!directOutput)return 11;
   N=int(outputBox.area()*4);result=directOutput;
   if(rgbOutput){
     // OFX wrote packed RGB. Expand in reverse within the admitted RGBA block.
     if(!isnan(result[3*N/4]))throw 22;
     for(int i=N/4-1;i>=0;--i){
       memmove(result+4*i,result+3*i,3*sizeof(float));result[4*i+3]=1.f;
     }
   }
 }
 if(!guardIntact(result+N))throw 22;
 if(!lib||!GetModuleHandleW(source.path.c_str())||(directOutput?!directWritten:sdkResult.size()!=N)||temporal||restricted||usedIdentity!=bool(b.identity)||glActive!=(b.gpu==1)||computeMode!=(b.gpu>1&&b.gpu<5?b.gpu:0))return 4;
 if(!directOutput&&!copyFinite(result,sdkResult.data(),N))return 6;
 if(directOutput&&!copyFinite(nullptr,result,N))return 6;
 if(encoding==2){ /* Explicit raw data output, no color conversion. */ }
 else if(sdkAlpha==kOfxImageUnPreMultiplied){
  for(int i=0;i<N;i+=4)for(int j=0;j<3;j++)result[i+j]*=result[i+3];
 }else if(sdkAlpha==kOfxImageOpaque){
  for(int i=3;i<N;i+=4)result[i]=1;
 }else if(sdkAlpha!=kOfxImagePreMultiplied)return 5;
 if(alphaPolicy){
  for(int i=0;i<N;i+=4){
   if(!isfinite(result[i+3]))return 6;
   if(alphaPolicy==2)for(int k=0;k<3;k++)result[i+k]*=matte[i+3];
   result[i+3]=matte[i+3];
  }
 }
 for(unsigned i=0;i<b.outputs.size();i++){
   if(!(q.requested&(1u<<i)))continue;
   auto&aux=b.outputs[i];auto it=results.find(aux.param);
   if(it==results.end()||it->second.size()<=aux.component||!isfinite(it->second.at(aux.component)))throw 76;
   q.aux[i]=float(it->second.at(aux.component));
 }
 if(nativeCanvas){
   auto&reply=*pendingResult;
   reply.pid=GetCurrentProcessId();reply.done=stamp;reply.count=N;
   strncpy_s(reply.trace,requestTrace.c_str(),_TRUNCATE);
   return 0;
 }
 q.pid=GetCurrentProcessId();q.done=stamp;q.count=N;q.identity=usedIdentity;
 q.reusedDevice=computeMode?compute.reuseHits:glActive?glctx.reuseHits:0;
 q.texIn=texturesIn;q.texOut=texturesOut;q.ns=elapsedNs;
 strncpy_s(q.renderer,renderer.c_str(),_TRUNCATE);
 return 0;
}
// No clip, OFX instance, parameter values, analysis key or input address
// survives the response. The module, context and bounded device storage may persist.
static void clearJob(){
 approveCanvas=nullptr;pendingInput=nullptr;
 if(pendingResult)UnmapViewOfFile(pendingResult);
 pendingResult=nullptr;
 nativeCanvas=0;outputBox={};requestTrace.clear();missingPlane.clear();
 encoding=0;vector<float>().swap(straightPixels);
 directOutput=nullptr;directWritten=false;compute.clear();inputs.clear();sequence.clear();owned.clear();fixedEnds.clear();layers.clear();selectedPlane.clear();
 renderView=0;fitBounds=projectLayer=0;rgbOutput=multiLayer=false;sampleLocation=.5;
 temporal=restricted=pluginError=usedIdentity=glActive=glRequested=false;
 sdkAlpha.clear();sdkResult.clear();vector<float>().swap(sdkResult);
 settings.clear();curves.clear();connected.clear();ords.clear();textValues.clear();button.clear();
 results.clear();normalScale.clear();response=BezierMap{};progressFraction=0;
 texturesIn=texturesOut=0;elapsedNs=0;glState=nullptr;plugin=nullptr;
 if(glctx.ctx&&!glctx.reuse)glctx.freeBlocks();
}
static int processMapping(HANDLE handle,uint32_t& effect){
 auto*q=(Payload*)MapViewOfFile(handle,FILE_MAP_WRITE,0,0,0);
 if(!q)return 10;
 MEMORY_BASIC_INFORMATION region{};
 int code=11;
 if(VirtualQuery(q,&region,sizeof(region))&&region.RegionSize>=sizeof(Payload)){
  if(effect==noImage)effect=q->which;
  if(q->which==effect){
   try{code=service(*q,(float*)(q+1),region.RegionSize-sizeof(Payload));}
   catch(int e){code=100+e;}catch(const bad_alloc&){code=108;}catch(...){code=12;}
  }
 }
 if(code&&pendingInput&&!missingPlane.empty())
   strncpy_s((pendingResult?pendingResult:pendingInput)->trace,missingPlane.c_str(),_TRUNCATE);
 clearJob();
 UnmapViewOfFile(q);return code;
}
int wmain(int argc,wchar_t**argv){
 SetErrorMode(SEM_FAILCRITICALERRORS|SEM_NOGPFAULTERRORBOX|SEM_NOOPENFILEERRORBOX);
 if(argc!=4)return 8;
 HANDLE h[3]{};
 for(int i=0;i<3;i++){
  wchar_t*end=nullptr;h[i]=(HANDLE)wcstoull(argv[i+1],&end,10);
  if(!h[i]||*end||!SetHandleInformation(h[i],HANDLE_FLAG_INHERIT,0))return 9;
 }
 auto*slot=(Mailbox*)MapViewOfFile(h[0],FILE_MAP_WRITE,0,0,sizeof(Mailbox));
 if(!slot)return 10;
 uint32_t effect=noImage;
 childSlot=slot;childReady=h[1];childDone=h[2];
 for(;;){
  const bool warm=compute.hasBlocks()||glctx.hasBlocks();
  DWORD state=WaitForSingleObject(h[1],warm?6000:15000);
  if(state==WAIT_TIMEOUT&&warm){
   compute.freeBlocks();glctx.freeBlocks();
   state=WaitForSingleObject(h[1],9000);
  }
  if(state==WAIT_TIMEOUT){
   if(InterlockedCompareExchange(&slot->state,2,0)==0)break;
   continue;
  }
  if(state!=WAIT_OBJECT_0)return 11;
  if(slot->state==2)break;
  if(slot->state!=1||slot->request!=++serial||serial>128)return 11;
  HANDLE section=(HANDLE)slot->transfer;
  int rc=processMapping(section,effect);
  CloseHandle(section);
  if(slot->state==2)break;
  slot->response=serial;slot->status=rc;
  InterlockedExchange(&slot->state,0);
  if(!SetEvent(h[2]))return 11;
  if(rc)break;
 }
 if(lib)FreeLibrary(lib);
 UnmapViewOfFile(slot);for(auto value:h)CloseHandle(value);
 return 0;
}
