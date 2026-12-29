// SPDX-License-Identifier: GPL-3.0-or-later
#include <vector>
#include <string>
#include <map>
#include <fstream>
#include <cstdio>
using namespace std;
#include "bindings.hh"
#include "channel.hh"
#include "transfer.hh"
#include "example_worker.hh"
#include "runner.hh"
static void explain(const Binding&b,Reply&r,DWORD rc){
   if(rc==180)strcpy_s(r.diagnostic,"OFX requested unavailable samples. Connect the requested frames or adjust the time range.");
   else if(rc==191)strcpy_s(r.diagnostic,"Invalid OFX ROI, time range, output PAR or format. Canvas mode requires square pixels.");
   else if(rc==192)strcpy_s(r.diagnostic,"The OFX effect does not support independent image domains.");
   else if(rc==193)strcpy_s(r.diagnostic,"The OFX effect cannot run in generator context.");
   else if(rc==901)strcpy_s(r.diagnostic,"Could not start OFX child. Check node policy and worker budget.");
   else if(rc==190)strcpy_s(r.diagnostic,"Could not unpremultiply the input safely. Check alpha and RGB.");
   else if(rc==181)strcpy_s(r.diagnostic,"No compatible GPU or system driver for the requested API.");
   else if(rc==185||rc==186||rc==188||rc==1102)strcpy_s(r.diagnostic,"GPU render or device transfer failed. No automatic CPU fallback.");
   else if(rc==187||rc==189)strcpy_s(r.diagnostic,"OFX no longer supports the requested compute mode.");
   else if(rc==101&&b.gpu>1)strcpy_s(r.diagnostic,"GPU action failed. Check the OFX plugin and requested device.");
   else if(rc==101&&b.gpu)strcpy_s(r.diagnostic,"OFX OpenGL render failed. Check GLSL, shader inputs and the device.");
   else if(rc==101)strcpy_s(r.diagnostic,"OFX action failed. Check source images, program and parameters.");
   else if(rc==903)strcpy_s(r.diagnostic,"OFX child stopped or sent an invalid reply.");
   else if(rc==182)strcpy_s(r.diagnostic,"OFX bundle missing, changed or unloadable");
   else if(rc==183)strcpy_s(r.diagnostic,"OFX ID or version mismatch");
   else if(rc==902)strcpy_s(r.diagnostic,"OFX render exceeded 60 s");
   else if(rc==121)strcpy_s(r.diagnostic,"OFX requested a missing time, view or mask sample");
   else if(rc==161)strcpy_s(r.diagnostic,"Invalid OFX parameter set for the selected context.");
   else if(rc==107||rc==162)strcpy_s(r.diagnostic,"OFX requires a different image, clip or alpha format");
   else if(rc==122)strcpy_s(r.diagnostic,"OFX exceeded the image bounds. Child stopped.");
   else if(rc==123||rc==6)strcpy_s(r.diagnostic,"OFX output contains missing or non-finite pixels");
   else if(rc==171||rc==172)strcpy_s(r.diagnostic,"OFX needs a hardware OpenGL context. Choose the CPU node if available.");
   else if(rc==173||rc==174)strcpy_s(r.diagnostic,"OFX GPU texture transfer failed");
   else if(rc==175)strcpy_s(r.diagnostic,"Curve X must increase. Avoid reversed or crossing handles.");
   else if(rc==176)strcpy_s(r.diagnostic,"OFX analysis produced no value. Check reference, current frame and search area.");
   else if(rc==177)strcpy_s(r.diagnostic,"OFX reported a render error. Check clips and parameters.");
   else if(rc==178)strcpy_s(r.diagnostic,"OFX output bounds are invalid or exceed the intermediate canvas budget.");
   else if(rc==179)strcpy_s(r.diagnostic,"Selected OFX output plane is missing. Connect the named layer or select Color.");
   else if(rc==215)strcpy_s(r.diagnostic,"OFX reported a restriction. No image was committed.");
   else sprintf_s(r.diagnostic,"OFX child failed %lu in %.39s",rc,b.effect.c_str());
}
#include "canvas_worker.hh"
static uint32_t run(const Task&t,Reply&r){
 Section in(t.input),output(t.output);
 if(t.header.opcode==FillOutput)return pending.fill(t,r,output);
 pending.cancel();
 if(!t.input||!t.output||t.source_size||t.release_event||t.session||t.tick||t.triangles)return Unsupported;
 auto it=find_if(bindings.begin(),bindings.end(),[&](const Binding&b){return same(t.effect,b.effect.c_str());});
 if(it==bindings.end())return Unsupported;
 const auto&b=*it;
 if(b.canvas)return pending.describe(t,r,in,output,b);
 const auto W=t.header.reserved,Y=t.reserved;
 const unsigned imgs=unsigned(b.clips.size()),controls=unsigned(b.controls.size());
 const unsigned dst=imgs+controls,end=dst+1+unsigned(b.outputs.size());
 if(!W||!Y||W>3840||Y>2160||uint64_t(W)*Y!=t.count||t.column!=end+(!b.curve.empty())||
     t.header.opcode!=(b.gpu?SocketBatchGPU:SocketBatch))return Unsupported;
 const size_t N=t.count*4,bytes=4*N,table=t.column*sizeof(SocketPlane);
 if(!in.map(FILE_MAP_READ,table))return MappingFailed;
 vector<SocketPlane> p(t.column);memcpy(p.data(),in.data,table);
 size_t off=table,outBytes=0,packed=0;
 bool image=false;
 for(unsigned i=0;i<end;i++){
  const auto&d=p[i];bool clip=i<imgs,main=i==dst,aux=i>dst;
  const char*name=clip?b.clips[i].socket.c_str():main?"result":aux?b.outputs[i-dst-1].socket.c_str():b.controls[i-imgs].socket.c_str();
  unsigned width=clip?b.clips[i].width:main?4:aux?1:b.controls[i-imgs].width;
  if(!same(d.id,name)||d.type!=width||d.stride!=width*4)return Unsupported;
  if(i>=dst&&!d.access&&!d.offset&&!d.count)continue;
  bool plane=d.shape==ImagePlane;
  if(d.access!=(i>=dst?2:1)||(d.shape!=Single&&!(plane&&(clip||main)))||d.count!=(plane?t.count:1)||d.offset!=(i>=dst?outBytes:off))return Unsupported;
  if(clip&&!plane&&b.clips[i].required){
   sprintf_s(r.diagnostic,"OFX needs a full image on %.39s",name);return InvalidProgram;
  }
  if(i<dst){
   off+=d.count*d.stride;
   if(clip&&plane){image=true;packed+=d.count*d.stride;}
  }else{
   if(main&&plane!=image)return Unsupported;
   outBytes+=d.count*d.stride;
  }
 }
 if(!image||!outBytes){strcpy_s(r.diagnostic,"OFX needs at least one image to set the canvas");return InvalidProgram;}
 size_t curveBytes=0;
 if(!b.curve.empty()){
   const auto&d=p[end];
   if(!same(d.id,"$curve")||d.type!=Vec3||d.access!=1||d.stride!=12||d.shape!=BezierOpen||
       d.count<6||d.count>3072||d.count%3||d.offset!=off){
     strcpy_s(r.diagnostic,"Use one open 2D Bezier curve with 2 to 1024 points");return InvalidProgram;
   }
   curveBytes=d.count*12;off+=curveBytes;
 }
 const size_t total=sizeof(Payload)+packed+curveBytes+bytes+guardFloats*4;
 if(total>maxTransfer){strcpy_s(r.diagnostic,"Too many full-resolution OFX planes. Reduce size or disconnect optional clips.");return InvalidProgram;}
 if(!in.map(FILE_MAP_READ,off)||!output.map(FILE_MAP_WRITE,outBytes))return MappingFailed;
 auto&runner=pool.get(unsigned(it-bindings.begin()),b.gpu!=0,total);
 PrivateJob child;
 const bool cache=b.gpu&&total<=SpareSection::cap&&!GetEnvironmentVariableW(L"QX_OFX_NO_REUSE",nullptr,0);
 if(!cache)runner.spare.drop();
 const bool hit=cache&&runner.spare.take(child,total);
 if(!hit&&!child.make(total))return MappingFailed;
 auto&q=*child.p;q.magic=stamp;q.which=unsigned(it-bindings.begin());q.w=W;q.h=Y;
 auto*buf=(float*)(child.p+1);size_t cursor=0;
 auto values=[&](unsigned i){return (const float*)((const char*)in.data+p[i].offset);};
 for(unsigned i=0;i<dst;i++){
  auto&d=p[i];auto v=values(i);
  if(i<imgs){
   q.image[i]=noImage;
   if(d.shape!=ImagePlane)continue;
   auto im=buf+cursor;size_t count=d.count*d.type;
   if(!copyFinite(im,v,count))return InvalidProgram;
   q.image[i]=uint32_t(cursor);cursor+=count;
  }else{
   auto&c=b.controls[i-imgs];
   for(unsigned j=0;j<c.width;j++){
    float x=v[j];
    if(!isfinite(x)||x<float(c.lo[j])||x>float(c.hi[j])){
      sprintf_s(r.diagnostic,"OFX %.39s outside [%g, %g]",c.socket.c_str(),c.lo[j],c.hi[j]);return InvalidProgram;
    }
    q.control[i-imgs][j]=x;
   }
  }
 }
 q.inputs=uint32_t(cursor);q.curvePoints=uint32_t(curveBytes/36);
 if(curveBytes){
   auto v=values(end);
   if(any_of(v,v+curveBytes/4,[](float x){return !isfinite(x)||abs(x)>1.e7f;}))return InvalidProgram;
   memcpy(buf+cursor,v,curveBytes);cursor+=curveBytes/4;
 }
 if(cursor*4!=packed+curveBytes)return Unsupported;
 float*result=buf+cursor;q.outputStart=uint32_t(cursor);
 fill_n(result,N,numeric_limits<float>::quiet_NaN());
 fill_n(result+N,guardFloats,guardWord);
 for(unsigned i=dst+1;i<end;i++)if(p[i].access)q.requested|=1u<<(i-dst-1);
 bool rgb=false;
 for(unsigned j=0;j<controls;j++)if(b.controls[j].mode==Rgb)rgb=q.control[j][0]>=.5f;
 DWORD pid=0,rc=runner.execute(child,pid,rgb);
 if(rc==1101)return GpuOom;
 if(rc==108)return CpuOom;
 if(rc||q.done!=stamp||!pid||q.pid!=pid||q.count!=N||GetModuleHandleW(binaries.at(b.bundle).path.c_str())||
    (b.gpu&&b.gpu!=5&&(!q.texOut||q.renderer[0]==0))||(b.gpu==5&&(q.texIn||q.texOut||q.ns||q.renderer[0]))||q.identity!=b.identity){
   if(!rc)runner.reset();
   explain(b,r,rc);
   return ComputationFailed;
 }
 if(!guardIntact(result+N)){
   runner.reset();strcpy_s(r.diagnostic,"OFX wrote past the image bounds. Child stopped.");return ComputationFailed;
 }
 for(unsigned i=dst+1;i<end;i++)if(p[i].access&&!isfinite(q.aux[i-dst-1]))return ComputationFailed;
 if(!copyFinite(p[dst].access?(float*)output.data:nullptr,result,N)){
  runner.reset();strcpy_s(r.diagnostic,"OFX returned invalid pixel data.");return ComputationFailed;
 }
 for(unsigned i=dst+1;i<end;i++)if(p[i].access)memcpy((char*)output.data+p[i].offset,&q.aux[i-dst-1],4);
 r.bytes=outBytes;r.count=outBytes/4;r.stride=4;r.format=SocketPlanes;r.access=2;
 wchar_t audit[2]{};
 if(GetEnvironmentVariableW(L"QX_OFX_LAB_TRACE",audit,2)==1&&audit[0]==L'1'){
   for(char& ch:q.renderer)if(ch<32||ch>126)ch=' ';
   sprintf_s(r.diagnostic,"WARNING OFX reuse %u/%u worker %lu child %lu %s %llu ns %u in %u out %.52s",unsigned(hit),q.reusedDevice,GetCurrentProcessId(),pid,b.gpu==5?"PluginGPU":b.gpu?"GPU":q.identity?"Identity":"CPU",q.ns,q.texIn,q.texOut,q.renderer);
   size_t n=strlen(r.diagnostic);while(n&&r.diagnostic[n-1]==' ')r.diagnostic[--n]=0;
 }
 if(cache)runner.spare.keep(child);
 return Ok;
}
