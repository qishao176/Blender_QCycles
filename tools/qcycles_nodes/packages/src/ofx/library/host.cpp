// SPDX-License-Identifier: GPL-3.0-or-later
// QCycles OFX Loader. Single-instance CPU, OpenGL, CUDA and OpenCL host, Windows x64, OpenFX C ABI.
#define NOMINMAX
#include <windows.h>
#include <shlobj.h>
#pragma comment(lib,"shell32.lib")
#include "ofxGPURender.h"
#include <cuda.h>
#define CL_TARGET_OPENCL_VERSION 120
#include <CL/cl.h>
#include <cmath>
#include <cstdio>
#include <cstdarg>
#include <vector>
#include <string>
#include <map>
#include <algorithm>
#include <mutex>
#include <fstream>
#include "ofxImageEffect.h"
#include "ofxMemory.h"
#include "ofxParametricParam.h"
#include "nuke/fnOfxExtensions.h"
#include <iomanip>
#include <tuple>
#include "ofxMultiThread.h"
#include "ofxMessage.h"
#include "ofxProgress.h"
#include "ofxTimeLine.h"
#include "ofxhPropertySuite.h"
using namespace std;
using namespace OFX::Host::Property;
using PS=OfxPropertySetHandle;
using E=OfxImageEffectHandle;
using C=OfxImageClipHandle;
using H=OfxParamHandle;
using P=OfxParamSetHandle;
using M=OfxImageMemoryHandle;
using L=OfxMutexHandle;
#include <sstream>
#include <chrono>
#include <memory>
#include "QX_wire.hh"
#include "channel.hh"
#include "transfer.hh"
int W=96,Y=64,N=W*Y*4,frame=1,last=1,passes=2;bool save=false;
string pattern="chart";
map<string,vector<double>> settings,curves;
vector<string> connected;
// A sample is one named, explicitly supplied image at one time and view.
using Sample=tuple<string,long long,int>;
static Sample sampleKey(const string&n,double t,int v){return {n,llround(t*1000000.),v};}
struct ImageRef{const float* data;int components;PixelBox box{};};
static unsigned nativeCanvas=0; // 1 independent inputs, 2 generator context
static PixelBox outputBox{};
static string requestTrace,missingPlane;
// Supplied only by the child. Pauses before allocating or rendering the result.
static float* (*approveCanvas)(const PixelBox&)=nullptr;
static map<Sample,ImageRef> inputs;
static map<string,double> fixedEnds;
static map<Sample,vector<float>> owned;
static int viewCount=1,renderView=0;
static int fitBounds=0,projectLayer=0;
static bool rgbOutput=false,multiLayer=false;
static bool inspectRequests=false,probeClip=false,inspectUI=false;
static unsigned encoding=0;
// Convert only the private input copy, on request. Never mutate an SDK
// mapping, and never infer that zero-alpha RGB is recoverable.
static vector<float> straightPixels;
static double sampleLocation=.5;
static bool glRequested=false,glActive=false;
static unsigned computeMode=0;
static void prepareSamples(){
 if(!encoding)return;
 auto it=inputs.find(sampleKey("Source",frame,0));
 if(encoding>2||pattern!="wire"||it==inputs.end()||it->second.components!=4||computeMode||glRequested)throw 7;
 for(auto&[k,v]:inputs)if(&v!=&it->second&&v.components!=1)throw 7;
 if(encoding!=1)return;
 if(nativeCanvas&&it->second.box.area()*4!=N)throw 7;
 auto*src=it->second.data;straightPixels.resize(N);
 for(int i=0;i<N;i+=4){
   float a=src[i+3];straightPixels[i+3]=a;
   for(int j=0;j<3;j++){
     float x=a!=0?src[i+j]/a:0.f;
     if(!isfinite(x))throw 90;
     straightPixels[i+j]=x;
   }
 }
 it->second.data=straightPixels.data();
}
static bool honorIdentity=false,usedIdentity=false,continuous=false;
static map<string,vector<tuple<int,double,double>>> ords;
static map<string,string> textValues;
static string button;
static map<string,vector<double>> results;
static map<string,vector<double>> normalScale;
// Direct output points only to an anonymous child job, never the SDK output.
static float* directOutput=nullptr;
static bool directWritten=false;
vector<float> sdkResult;
string sdkAlpha;
void configure(){
 ifstream file("case.txt");
 string op,n;
 while(file>>op){
   if(op=="scene"){file>>W>>Y>>frame>>last>>passes>>save>>pattern;continue;}
   if(op=="format"){file>>fitBounds>>rgbOutput>>multiLayer>>projectLayer>>sampleLocation;continue;}
   if(op=="compute"){file>>computeMode;continue;}
   if(op=="opengl"){file>>glRequested;continue;}
   if(op=="samples"){file>>encoding;continue;}
   if(op=="inspect_ui"){file>>inspectUI;continue;}
   if(op=="probe_clip"){file>>probeClip;continue;}
   if(op=="inspect"){file>>inspectRequests;continue;}
   if(op=="views"){file>>viewCount>>renderView;continue;}
   if(op=="identity"){file>>honorIdentity;continue;}
   if(op=="continuous"){file>>continuous;continue;}
   file>>quoted(n);
   if(op=="press"){button=n;continue;}
   if(op=="point"){double x,y;int id;file>>id>>x>>y;ords[n].emplace_back(id,x,y);continue;}
   if(op=="text"){string value;file>>quoted(value);textValues[n]=value;continue;}
   if(op=="input"||op=="fixed"){
     int view,channels,id;double at;file>>view>>at>>channels>>id;
     if(!file||W<1||W>3840||Y<1||Y>2160||(channels!=1&&channels!=4)||id<0||id>1024||!isfinite(at)||at<1||at>last)throw 62;
     auto key=sampleKey(n,at,view);
     auto&data=owned[key];data.resize(W*Y*channels);
     ifstream f("plane_"+to_string(id)+".f32",ios::binary);
     f.read((char*)data.data(),data.size()*4);
     if(!f||f.peek()!=EOF||any_of(data.begin(),data.end(),[](auto x){return !isfinite(x);}))throw 62;
     inputs[key]={data.data(),channels};if(op=="fixed")fixedEnds[n]=max(fixedEnds[n],at);continue;
   }
   if(op=="connect"){connected.push_back(n);continue;}
   string rest;getline(file,rest);istringstream s(rest);double v;
   while(s>>v)(op=="linear"?curves:settings)[n].push_back(v);
 }
 if(W<1||Y<1||W>3840||Y>2160||frame<1||frame>last||last>32||passes<1||passes>10)throw 60;
 N=W*Y*4;
 if(viewCount<1||viewCount>2||renderView<0||renderView>=viewCount)throw 60;
}
static ofstream logfout;
template<class... T> void logline(T... t){if(!logfout.is_open())return;((logfout<<t),...);logfout<<endl;}
struct Props:Set {
 void add(const char*k,TypeEnum t=eString,int n=1,const char*v=nullptr){createProperty({k,t,n,false,v});}
 void s(const char*k,const string&v,int i=0){add(k,eString,0);setStringProperty(k,v,i);}
 void i(const char*k,int v,int j=0){add(k,eInt,0);setIntProperty(k,v,j);}
 void d(const char*k,double v,int j=0){add(k,eDouble,0);setDoubleProperty(k,v,j);}
 void xy(const char*k,double x,double y){d(k,x);d(k,y,1);}
 void ptr(const char*k,void*v){add(k,ePointer);setPointerProperty(k,v);}
 bool has(const char*k,const string&v){return findStringPropValueIndex(k,v)>=0;}
 void labels(const char*n){s(kOfxPropName,n);s(kOfxPropLabel,n);add(kOfxPropShortLabel);add(kOfxPropLongLabel);add(kOfxPropIcon,eString,0);}
};
#include "bezier.hh"
struct Param:Props{
 int bezierLane=-1;
 int order=0;bool isCurve=false,isBytes=false;
 map<int,vector<pair<double,double>>> lines;
 map<double,vector<double>> keyed;
 vector<unsigned char> data;
 TypeEnum kind=eNone; int dim=1;
 double dv[4]={};int iv[4]={};string sv;
 void init(const char*t,const char*n){
  labels(n);s(kOfxPropType,kOfxTypeParameter);s(kOfxParamPropType,t);
  string a=t;
  if(a==kFnOfxParamTypeViewPair)a=kOfxParamTypeInteger2D;
  if(a==kFnOfxParamTypeViewChooser)a=kOfxParamTypeInteger;
  if(a==kOfxParamTypeParametric){
    isCurve=true;i(kOfxParamPropParametricDimension,1);add(kOfxParamPropParametricUIColour,eDouble,0);
    ptr(kOfxParamPropParametricInteractBackground,nullptr);xy(kOfxParamPropParametricRange,0,1);
    for(auto k:{kOfxParamPropMin,kOfxParamPropMax,kOfxParamPropDisplayMin,kOfxParamPropDisplayMax})add(k,eDouble,0);
  }
  if(a==kOfxParamTypeBytes){isBytes=true;ptr(kOfxParamPropDefault,nullptr);}
  if(a==kOfxParamTypeRGB||a==kOfxParamTypeRGBA||a.find("Double")!=string::npos)kind=eDouble;
  else if(a==kOfxParamTypeChoice||a==kOfxParamTypeBoolean||a.find("Integer")!=string::npos)kind=eInt;
  else if(a==kOfxParamTypeString||a==kOfxParamTypeCustom)kind=eString;
  dim=a==kOfxParamTypeRGBA?4:(a==kOfxParamTypeRGB||a.find("3D")!=string::npos)?3:a.find("2D")!=string::npos?2:1;
  if(kind!=eNone)add(kOfxParamPropDefault,kind,dim);
  if(kind==eDouble||kind==eInt){
   for(auto k:{kOfxParamPropMin,kOfxParamPropDisplayMin})add(k,kind,dim,"-1000000");
   for(auto k:{kOfxParamPropMax,kOfxParamPropDisplayMax})add(k,kind,dim,"1000000");
  }
  for(auto k:{kOfxParamPropChoiceOption,kOfxParamPropPageChild,kOfxParamPropDimensionLabel,kOfxParamPropHint,kOfxParamPropParent,kOfxParamPropStringMode,kOfxParamPropDoubleType,kOfxParamPropCacheInvalidation,kOfxParamPropDefaultCoordinateSystem})add(k,eString,0);
  s(kOfxParamPropScriptName,n);s(kOfxParamPropDefaultCoordinateSystem,kOfxParamCoordinatesCanonical);
  for(auto k:{kOfxParamPropAnimates,kOfxParamPropIsAnimating,kOfxParamPropIsAutoKeying,kOfxParamPropSecret,kOfxParamPropGroupOpen,kOfxParamPropStringFilePathExists,kOfxParamPropPluginMayWrite})i(k,0);
  for(auto k:{kOfxParamPropEnabled,kOfxParamPropEvaluateOnChange,kOfxParamPropCanUndo,kOfxParamPropPersistant})i(k,1);
  d(kOfxParamPropIncrement,1);i(kOfxParamPropDigits,3);ptr(kOfxParamPropDataPtr,nullptr);ptr(kOfxParamPropInteractV1,nullptr);
 }
 void defaults(){
   for(int j=0;j<dim;j++){
    if(kind==eDouble){
      dv[j]=getDoubleProperty(kOfxParamPropDefault,j);
      if(getDimension(kOfxParamPropDefaultCoordinateSystem)&&getStringProperty(kOfxParamPropDefaultCoordinateSystem)==kOfxParamCoordinatesNormalised){
        auto type=getDimension(kOfxParamPropDoubleType)?getStringProperty(kOfxParamPropDoubleType):string();
        if(dim==2)dv[j]*=j?Y:W;
        else if(dim==1)dv[j]*=(type==kOfxParamDoubleTypeY||type==kOfxParamDoubleTypeYAbsolute)?Y:W;
      }
    }
    if(kind==eInt)iv[j]=getIntProperty(kOfxParamPropDefault,j);
    if(kind==eString)sv=getStringProperty(kOfxParamPropDefault);
   }
 }
 int transfer(va_list a,bool write){
  if(isBytes){
    auto block=va_arg(a,OfxBytes*);if(!block)return 9;
    if(write){if(block->length>32ull*1024*1024)return 8;
      if(block->data&&block->length)data.assign(block->data,block->data+block->length);else data.clear();}
    else{block->data=data.empty()?nullptr:data.data();block->length=data.size();}
    return 0;
  }
  for(int j=0;j<dim;j++){
   if(kind==eDouble){if(write)dv[j]=va_arg(a,double);else *va_arg(a,double*)=dv[j];}
   else if(kind==eInt){if(write)iv[j]=va_arg(a,int);else *va_arg(a,int*)=iv[j];}
   else if(kind==eString){if(write){auto v=va_arg(a,const char*);sv=v?v:"";}else *va_arg(a,char**)=sv.data();}
   else return 5;
  }return 0;
 }
};
#include "parametric.hh"
#include "animation.hh"
struct Clip:Props{
 string name;int seed=0;bool fp=false; Props img;vector<float> f;vector<unsigned char>b;bool connected=false;double atTime=0;
};
struct Effect:Props{map<string,Param> params;map<string,Clip> clips;Props paramset;};
OfxParameterSuiteV1 params={
 [](P h,const char*t,const char*n,PS*out){auto&p=((Effect*)h)->params[n];p.init(t,n);p.order=int(((Effect*)h)->params.size());if(out)*out=p.getHandle();return 0;},
 [](P h,const char*n,H*out,PS*pr){auto&m=((Effect*)h)->params;if(!m.count(n))return 3;auto&p=m.at(n);if(out)*out=(H)&p;if(pr)*pr=p.getHandle();return 0;},
 [](P h,PS*out){*out=((Effect*)h)->paramset.getHandle();return 0;},
 [](H h,PS*out){*out=((Param*)h)->getHandle();return 0;},
 getv,gett,derivative,integral,setv,sett,numKeys,keyTime,keyIndex,deleteKey,deleteKeys,[](H,H,double,const OfxRangeD*){return 5;},[](P,const char*){return 0;},[](P){return 0;}
};
#include "planes.hh"
bool temporal=false;
int fetchFrame(C,double,const OfxRectD*,PS*);
int fetchBounds(C,double,int,OfxRectD*);
map<Sample,unique_ptr<Clip>> sequence;
OfxImageEffectSuiteV1 images={
 [](E e,PS*p){*p=((Effect*)e)->getHandle();return 0;},[](E e,P*p){*p=(P)e;return 0;},
 [](E e,const char*n,PS*p){auto&c=((Effect*)e)->clips[n];c.labels(n);c.s(kOfxPropType,kOfxTypeClip);
 for(auto k:{kOfxImageClipPropOptional,kOfxImageClipPropIsMask,kOfxImageEffectPropTemporalClipAccess,kOfxImageEffectPropSupportsTiles})c.i(k,0);
 c.add(kOfxImageEffectPropSupportedComponents,eString,0);c.add(kOfxImageClipPropFieldExtraction);if(p)*p=c.getHandle();return 0;},
 [](E e,const char*n,C*out,PS*p){auto&m=((Effect*)e)->clips;if(!m.count(n))return 9;auto&c=m.at(n);if(out)*out=(C)&c;if(p)*p=c.getHandle();return 0;},
 [](C h,PS*p){*p=((Clip*)h)->getHandle();return 0;},
 fetchFrame,
 [](PS){return 0;},[](C h,double t,OfxRectD*r){return fetchBounds(h,t,renderView,r);},[](E){return 0;},
 [](E,size_t n,M*m){*m=(M)malloc(n);return *m?0:8;},[](M m){free(m);return 0;},[](M m,void**p){*p=m;return 0;},[](M){return 0;}
};
OfxMultiThreadSuiteV1 threads={
 [](OfxThreadFunctionV1 f,unsigned,void*p){f(0,1,p);return 0;},[](unsigned*n){*n=1;return 0;},[](unsigned*i){*i=0;return 0;},[](){return 0;},
 [](L*m,int n){auto v=new recursive_mutex;*m=(L)v;while(n-->0)v->lock();return 0;},[](L m){delete (recursive_mutex*)m;return 0;},
 [](L m){((recursive_mutex*)m)->lock();return 0;},[](L m){((recursive_mutex*)m)->unlock();return 0;},[](L m){return ((recursive_mutex*)m)->try_lock()?0:1;}
};
OfxMemorySuiteV1 mem={[](void*,size_t n,void**p){*p=malloc(n);return *p?0:8;},[](void*p){free(p);return 0;}};
bool restricted=false,pluginError=false;
int message(void*,const char*t,const char*,const char*fmt,...){
 if(t&&(!strcmp(t,kOfxMessageError)||!strcmp(t,kOfxMessageFatal)))pluginError=true;
 string s=fmt?fmt:"";for(auto&c:s)c=char(tolower((unsigned char)c));
 if(s.find("licens")!=string::npos||s.find("activat")!=string::npos||s.find("watermark")!=string::npos){
  restricted=true;logline("restriction reported");
  for(auto term:{"licens","activat","watermark","background","render node","trial","server","connect","permission","unsupported","host","timeout","expired","not found","denied","error","failed"})
    if(s.find(term)!=string::npos)logline("category ",term);
 }
 logline("message ",t);return !strcmp(t,kOfxMessageQuestion)?kOfxStatReplyNo:0;
}
OfxMessageSuiteV2 msgs={message,message,[](void*){return 0;}};
double progressFraction=0;
OfxProgressSuiteV1 prog={[](void*,const char*){progressFraction=0;return 0;},[](void*,double v){progressFraction=v;return 0;},[](void*){progressFraction=1;return 0;}};
OfxTimeLineSuiteV1 timeline={[](void*,double*t){*t=frame;return 0;},[](void*,double t){return t==frame?0:1;},[](void*,double*a,double*b){*a=1;*b=last;return 0;}};
const auto raw=(const OfxPropertySuiteV1*)GetSuite(1);
template<class V> auto traced(int(*fn)(PS,const char*,int,V)){return fn;}
#define TRACE(fn,V) [](PS h,const char*k,int i,V v){int r=raw->fn(h,k,i,v);if(r&&strcmp(k,"OfxParamPropLayoutHint")&&strcmp(k,"OfxParamPropLayoutPadWidth"))logline("property ",#fn," ",k," ",r);return r;}
OfxPropertySuiteV1 tracedProps={
TRACE(propSetPointer,void*),TRACE(propSetString,const char*),TRACE(propSetDouble,double),TRACE(propSetInt,int),
TRACE(propSetPointerN,void*const*),TRACE(propSetStringN,const char*const*),TRACE(propSetDoubleN,const double*),TRACE(propSetIntN,const int*),
TRACE(propGetPointer,void**),TRACE(propGetString,char**),TRACE(propGetDouble,double*),TRACE(propGetInt,int*),
TRACE(propGetPointerN,void**),TRACE(propGetStringN,char**),TRACE(propGetDoubleN,double*),TRACE(propGetIntN,int*),raw->propReset,raw->propGetDimension};
#include "gl_host.hh"
#include "compute.hh"
extern FnOfxImageEffectPlaneSuiteV2 viewSuite;
extern FnOfxImageEffectPlaneSuiteV1 viewSuite1;
const void* fetch(PS,const char*n,int v){
 string s=n;
 if(s==kFnOfxImageEffectPlaneSuite&&v==2)return &viewSuite;
 if(v==1){
 if(s==kFnOfxImageEffectPlaneSuite)return &viewSuite1;
 if(s==kOfxParametricParameterSuite)return &parametrics;
 if(s==kOfxOpenGLRenderSuite&&glRequested&&glctx.ctx)return &glsuite;
 if(s==kOfxImageEffectSuite)return &images;
 if(s==kOfxPropertySuite)return &tracedProps;
 if(s==kOfxProgressSuite)return &prog;
 if(s==kOfxTimeLineSuite)return &timeline;
 if(s==kOfxParameterSuite)return &params;
 if(s==kOfxMemorySuite)return &mem;
 if(s==kOfxMultiThreadSuite)return &threads;
 }
 if(s==kOfxMessageSuite&&(v==1||v==2))return &msgs;
 logline("unavailable ",s," ",v);return nullptr;
}

const char* contexts[]={kOfxImageEffectContextFilter,kOfxImageEffectContextGeneral,kOfxImageEffectContextTransition,kOfxImageEffectContextGenerator};
const char* backends[]={kOfxImageEffectPropCudaRenderSupported,kOfxImageEffectPropOpenGLRenderSupported,kOfxImageEffectPropMetalRenderSupported,kOfxImageEffectPropOpenCLRenderSupported,kOfxImageEffectPropOpenCLSupported,kOfxImageEffectPropCudaStreamSupported};
void setup(Props&h){
 for(auto k:backends)h.s(k,"false");
 compute.setup(h);
 if(glRequested){glctx.create();h.s(kOfxImageEffectPropOpenGLRenderSupported,"true");h.s(kOfxOpenGLPropPixelDepth,kOfxBitDepthFloat);}
 h.labels("org.qcycles.ofxloader");h.s(kOfxPropLabel,"QCycles OFX Loader");h.s(kOfxPropType,kOfxTypeImageEffectHost);
 h.i(kOfxPropAPIVersion,1);h.i(kOfxPropAPIVersion,4,1);h.i(kOfxPropVersion,2);h.i(kOfxPropVersion,0,1);h.s(kOfxPropVersionLabel,"2.0");h.i(kOfxParamHostPropSupportsParametricAnimation,0);
 h.i(kOfxImageEffectHostPropIsBackground,1);h.i(kOfxPropVersion,0,2);
 h.i(kOfxImageEffectInstancePropSequentialRender,0);h.i(kOfxImageEffectPropRenderQualityDraft,0);
 h.i(kOfxParamHostPropSupportsStrChoice,0);h.i(kOfxParamHostPropSupportsStrChoiceAnimation,0);
 h.s(kOfxImageEffectHostPropNativeOrigin,kOfxHostNativeOriginBottomLeft);h.ptr(kOfxPropHostOSHandle,nullptr);
 for(auto k:{kOfxImageEffectPropSupportsMultipleClipDepths,kOfxImageEffectPropSupportsMultipleClipPARs,kOfxImageEffectPropTemporalClipAccess,kOfxImageEffectPropSupportsTiles,kOfxImageEffectPropSupportsMultiResolution,kOfxImageEffectPropSupportsOverlays,kOfxImageEffectPropSetableFrameRate,kOfxImageEffectPropSetableFielding,kOfxParamHostPropSupportsCustomInteract,kOfxParamHostPropSupportsBooleanAnimation,kOfxParamHostPropSupportsStringAnimation,kOfxParamHostPropSupportsChoiceAnimation,kOfxParamHostPropSupportsCustomAnimation,kOfxParamHostPropMaxPages})h.i(k,0);
 h.i(kOfxImageEffectPropSupportsMultiResolution,nativeCanvas?1:0);
 h.i(kOfxImageEffectPropTemporalClipAccess,1);h.s(kOfxImageEffectPropCPURenderSupported,"true");h.i(kOfxParamHostPropMaxParameters,-1);h.i(kOfxParamHostPropPageRowColumnCount,0,1);
 for(int j=0;j<4;j++)h.s(kOfxImageEffectPropSupportedContexts,contexts[j],j);
 h.i(kFnOfxImageEffectPropMultiPlanar,multiLayer);
 if(rgbOutput)h.s(kOfxImageEffectPropSupportedComponents,kOfxImageComponentRGB,2);
 h.s(kOfxImageEffectPropSupportedComponents,kOfxImageComponentRGBA);h.s(kOfxImageEffectPropSupportedComponents,kOfxImageComponentAlpha,1);
 h.s(kOfxImageEffectPropSupportedPixelDepths,kOfxBitDepthFloat);
}
static void setBox(Clip&c,PixelBox box,int ch){
  const int rect[]={box.x,box.y,box.x+int(box.w),box.y+int(box.h)};
  for(int i=0;i<4;i++){
    c.i("OfxImageClipPropFormat",rect[i],i);
    c.img.i(kOfxImagePropBounds,rect[i],i);
    c.img.i(kOfxImagePropRegionOfDefinition,rect[i],i);
  }
  c.img.i(kOfxImagePropRowBytes,int(box.w)*ch*4);
}
void initclip(Clip&c,const string&n,int seed,bool fp,double at,int view=0){
 c.name=n;c.fp=fp;c.seed=seed;c.atTime=at;
 bool output=n=="Output";bool rgba=c.has(kOfxImageEffectPropSupportedComponents,kOfxImageComponentRGBA);
 if(!rgba&&(output||!c.has(kOfxImageEffectPropSupportedComponents,kOfxImageComponentAlpha)))throw 7;
 int ch=rgba?4:1;
 auto comp=rgba?kOfxImageComponentRGBA:kOfxImageComponentAlpha;
 if(rgbOutput&&output){
   if(!c.has(kOfxImageEffectPropSupportedComponents,kOfxImageComponentRGB))throw 7;
   ch=3;comp=kOfxImageComponentRGB;
 }
 auto depth=fp?kOfxBitDepthFloat:kOfxBitDepthByte;
 c.connected=find(connected.begin(),connected.end(),n)!=connected.end()||output||!c.getIntProperty(kOfxImageClipPropOptional)||n=="Source"||n=="SourceFrom"||n=="SourceTo";
 if(pattern=="wire"){
   c.connected=output||inputs.count(sampleKey(n,at,view));
   if(!c.connected&&!c.getIntProperty(kOfxImageClipPropOptional))throw 62;
 }
 logline("clip ",n," ",ch," ",c.connected);
 c.i(kOfxImageClipPropConnected,c.connected);c.i(kOfxImageClipPropContinuousSamples,(pattern=="continuous"||continuous)&&!output);
 if(c.connected){
   c.s(kFnOfxImageEffectPropComponentsPresent,kFnOfxImagePlaneColour);int j=1;
   for(auto&layer:layers)if(layer.clip==n)c.s(kFnOfxImageEffectPropComponentsPresent,layer.plane,j++);
 }
 c.i("OfxImageClipPropFormat",W,2);c.i("OfxImageClipPropFormat",Y,3);
 c.s(kOfxImageClipPropUnmappedComponents,comp);c.s(kOfxImageClipPropUnmappedPixelDepth,depth);
 c.s(kOfxImageClipPropFieldOrder,kOfxImageFieldNone);
 c.d(kOfxImageEffectPropFrameRate,24);c.d(kOfxImageEffectPropUnmappedFrameRate,24);
 double end=fixedEnds.count(n)?fixedEnds.at(n):last;
 c.xy(kOfxImageEffectPropFrameRange,1,end);c.xy(kOfxImageEffectPropUnmappedFrameRange,1,end);
 auto&a=c.img;
 for(Props*p:{(Props*)&c,&a}){
 p->s(kOfxImageEffectPropPixelDepth,depth);p->s(kOfxImageEffectPropComponents,comp);p->d(kOfxImagePropPixelAspectRatio,1);
 p->s(kOfxImageEffectPropPreMultiplication,encoding==1&&n=="Source"?kOfxImageUnPreMultiplied:kOfxImagePreMultiplied);}
 a.s(kOfxPropType,kOfxTypeImage);a.s(kOfxImagePropField,kOfxImageFieldNone);a.s(kOfxImagePropUniqueIdentifier,n+"-"+to_string(at)+"-"+to_string(view));
 a.xy(kOfxImageEffectPropRenderScale,1,1);a.i(kOfxImagePropRowBytes,W*ch*(fp?4:1));
 for(auto k:{kOfxImagePropBounds,kOfxImagePropRegionOfDefinition}){a.i(k,W,2);a.i(k,Y,3);}
 int count=W*Y*ch;
 if(!c.connected)return;
 if(pattern=="wire"&&!output){
  auto it=inputs.find(sampleKey(n,at,view));
  if(!fp||it==inputs.end()||ch!=it->second.components)throw 62;
  if(nativeCanvas)setBox(c,it->second.box,ch);
  a.ptr(kOfxImagePropData,(void*)it->second.data);return;
 }
 if(output&&nativeCanvas){a.ptr(kOfxImagePropData,nullptr);return;}
 if(output&&directOutput){
  if(!fp||ch!=4||count!=N)throw 7;
  a.ptr(kOfxImagePropData,directOutput);return;
 }
 c.f.resize(count+16);if(!fp)c.b.resize(count+16);
 if(pattern!="wire")for(int j=0;j<count;j++){
 int x=(j/ch)%W,y=(j/ch)/W;
 float alpha=float((x/16+y/16)%5)*.25f;
 float rgb[]={float(x)/max(W-1,1),float(y)/max(Y-1,1),((x/8+y/8)%2)?.92f:.12f};
 float v=(ch==1||j%ch==3)?alpha:alpha*rgb[(j%ch+seed+view)%3];
 if(fp&&ch==4&&j%4==0&&y>=Y*7/8)v=alpha*(x<W/2?-0.25f:2.f);
 if((pattern=="time"||pattern=="continuous")&&ch==4){float a=float(.25+.03125*at);v=j%4==3?a:float(a*(.0625*at+rgb[j%4]));}
 if(pattern=="dots"&&ch==4){
  bool dot=(x==W/2&&y==Y/2)||(x==W/4&&y==3*Y/4)||(x==3*W/4&&y==Y/5);
  v=j%4==3?1.f:dot?4.f:0.f;
 }
 if(pattern=="flat")v=ch==1?0.5f:(j%4==3?1.f:0.375f);
 if(pattern=="ramp"&&ch==4)v=j%4==3?1.f:rgb[0];
 c.f[j]=v;if(!fp)c.b[j]=(unsigned char)round(255*clamp(v,0.f,1.f));
 }
 a.ptr(kOfxImagePropData,fp?(void*)c.f.data():(void*)c.b.data());
}
#include "views.hh"
OfxPlugin* plugin;
HANDLE monitorJob=nullptr,monitorPort=nullptr;
void jobstats(HANDLE,HANDLE);
void action(const char*k,Effect*e=nullptr,Props*in=nullptr,Props*out=nullptr,bool required=false){
 logline("begin ",k);int r=plugin->mainEntry(k,e,in?in->getHandle():nullptr,out?out->getHandle():nullptr);
 logline("end ",k," ",r);
 if(!strcmp(k,kOfxImageEffectActionRender)||!strcmp(k,kOfxActionCreateInstance))jobstats(monitorJob,monitorPort);
 if(r&&(required||r!=14))throw r;
 if(pluginError&&!restricted&&!strcmp(k,kOfxImageEffectActionRender))throw 77;
 if(restricted&&strcmp(k,kOfxActionDestroyInstance)&&strcmp(k,kOfxActionUnload))throw 115;
}
#include "domain.hh"
static void* glState=nullptr;
void run(Effect&e,bool fp){
 Props pref;
 pref.i(kOfxImageEffectFrameVarying,0);pref.i(kOfxImageClipPropContinuousSamples,0);pref.s(kOfxImageClipPropFieldOrder,kOfxImageFieldNone);
 for(auto&[n,c]:e.clips){
 pref.s(("OfxImageClipPropComponents_"+n).c_str(),c.getStringProperty(kOfxImageEffectPropComponents));
 pref.s(("OfxImageClipPropDepth_"+n).c_str(),c.getStringProperty(kOfxImageEffectPropPixelDepth));
 pref.d(("OfxImageClipPropPAR_"+n).c_str(),1);}
 pref.i("OfxImageClipPropFormat",W,2);pref.i("OfxImageClipPropFormat",Y,3);
 pref.d(kOfxImageEffectPropFrameRate,24);pref.s(kOfxImageEffectPropPreMultiplication,encoding==1?kOfxImageUnPreMultiplied:kOfxImagePreMultiplied);
 staticPreferences=nativeCanvas&&!e.getIntProperty(kOfxImageEffectPropTemporalClipAccess);
 try{action(kOfxImageEffectActionGetClipPreferences,&e,nullptr,&pref);}
 catch(...){staticPreferences=false;throw;}
 staticPreferences=false;
 for(auto&[n,c]:e.clips)if(c.connected){
   if(pref.getStringProperty(("OfxImageClipPropComponents_"+n).c_str())!=c.getStringProperty(kOfxImageEffectPropComponents)||pref.getStringProperty(("OfxImageClipPropDepth_"+n).c_str())!=c.getStringProperty(kOfxImageEffectPropPixelDepth)){logline("negotiation mismatch ",n);throw 7;}
 }
 logline("premult ",pref.getStringProperty(kOfxImageEffectPropPreMultiplication));
 if(save&&pattern!="wire")for(auto&[n,c]:e.clips)if(c.connected&&n=="Source")ofstream("source.f32",ios::binary).write((char*)c.f.data(),(c.f.size()-16)*4);
 auto&dst=e.clips.at("Output");
 auto mapped=pref.getStringProperty(kOfxImageEffectPropPreMultiplication);
 sdkAlpha=mapped;
 dst.s(kOfxImageEffectPropPreMultiplication,mapped);
 dst.img.s(kOfxImageEffectPropPreMultiplication,mapped);
 if(pref.getStringProperty("OfxImageClipPropComponents_Output")!=(rgbOutput?kOfxImageComponentRGB:kOfxImageComponentRGBA)||pref.getStringProperty("OfxImageClipPropDepth_Output")!=dst.getStringProperty(kOfxImageEffectPropPixelDepth))throw 7;
 Props arg;
 arg.s(kOfxImageEffectPropBehaviourWhenUnlicensed,kOfxUnlicensedFail);
 arg.d(kOfxPropTime,frame);arg.xy(kOfxImageEffectPropRenderScale,1,1);arg.i(kOfxImageEffectPropRenderWindow,W,2);arg.i(kOfxImageEffectPropRenderWindow,Y,3);
 arg.s(kOfxImageEffectPropFieldToRender,kOfxImageFieldNone);arg.xy(kOfxImageEffectPropFrameRange,frame,frame);arg.d(kOfxImageEffectPropFrameStep,1);
 for(auto k:{kOfxPropIsInteractive,kOfxImageEffectPropSequentialRenderStatus,kOfxImageEffectPropInteractiveRenderStatus,kOfxImageEffectPropRenderQualityDraft})arg.i(k,0);
 arg.i(kFnOfxImageEffectPropView,renderView);
 arg.i("OfxImageEffectPropRenderView",renderView);arg.i("OfxImageEffectPropViewsToRender",viewCount);
 for(auto k:{kOfxImageEffectPropCudaEnabled,kOfxImageEffectPropOpenGLEnabled,kOfxImageEffectPropMetalEnabled,kOfxImageEffectPropOpenCLEnabled})arg.i(k,0);
 compute.args(arg);
 if(glActive){arg.i(kOfxImageEffectPropOpenGLEnabled,1);arg.ptr(contextKey,glState);}
 if(rgbOutput&&mapped!=kOfxImageOpaque)throw 7;
 if(honorIdentity){
  Props result;result.s(kOfxPropName,"");result.d(kOfxPropTime,frame);result.i(kFnOfxImageEffectPropView,renderView);
  auto status=plugin->mainEntry(kOfxImageEffectActionIsIdentity,&e,arg.getHandle(),result.getHandle());
  logline("identity ",status);
  if(status==kOfxStatOK){
   auto name=result.getStringProperty(kOfxPropName);
   auto time=result.getDoubleProperty(kOfxPropTime);
   int view=result.getIntProperty(kFnOfxImageEffectPropView);
   auto it=e.clips.find(name);
   if(it==e.clips.end()||name=="Output"||!fp||!it->second.connected||it->second.getStringProperty(kOfxImageEffectPropComponents)!=kOfxImageComponentRGBA)throw 62;
   PS p=nullptr;
   if(fetchView((C)&it->second,time,view,kFnOfxImagePlaneColour,nullptr,&p))throw 21;
   void* addr=nullptr;if(raw->propGetPointer(p,kOfxImagePropData,0,&addr)||!addr)throw 62;
   sdkResult.assign((float*)addr,(float*)addr+N);
   if(any_of(sdkResult.begin(),sdkResult.end(),[](float v){return !isfinite(v);}))throw 23;
   if(save)ofstream("output.f32",ios::binary).write((char*)sdkResult.data(),N*4);
   logline("identity_ok ",name," ",time," ",view);usedIdentity=true;sdkAlpha=kOfxImagePreMultiplied;return;
  }
  if(status!=kOfxStatReplyDefault)throw 70;
 }
 Canvas canvas;
 if(nativeCanvas)canvas.native(e,dst,arg,pref);
 else canvas.prepare(e,dst,arg);
 if(inspectRequests&&logfout.is_open()){
   Props a(arg),roi,needed;
   for(int j=0;j<4;j++)a.d(kOfxImageEffectPropRegionOfInterest,arg.getIntProperty(kOfxImageEffectPropRenderWindow,j),j);
   for(auto&[n,c]:e.clips)if(n!="Output"){
     for(int j=0;j<4;j++)roi.d(("OfxImageClipPropRoI_"+n).c_str(),a.getDoubleProperty(kOfxImageEffectPropRegionOfInterest,j),j);
     needed.xy(("OfxImageClipPropFrameRange_"+n).c_str(),frame,frame);
   }
   auto request=[&](const char*act,Props&out,const string&prefix,const string&key){
     int status=plugin->mainEntry(act,&e,a.getHandle(),out.getHandle());
     logline(key,"_status ",status);
     if(status!=0)return;
     for(auto&[n,c]:e.clips)if(n!="Output"&&c.connected){
       string k=prefix+n;int len=out.getDimension(k.c_str());
       stringstream row;row.precision(14);row<<key<<" "<<hx(n);
       for(int j=0;j<min(len,128);j++)row<<" "<<out.getDoubleProperty(k.c_str(),j);
       logline(row.str());
     }
   };
   request(kOfxImageEffectActionGetRegionsOfInterest,roi,"OfxImageClipPropRoI_","roi");
   if(e.getIntProperty(kOfxImageEffectPropTemporalClipAccess))
      request(kOfxImageEffectActionGetFramesNeeded,needed,"OfxImageClipPropFrameRange_","needed");
 }
 requestLayer(e,arg,plugin);
 vector<float> base;
 for(int pass=0;pass<passes;pass++){
 float* renderTarget=directOutput?directOutput:dst.f.data();
 if(directOutput){
   if(passes!=1||(!nativeCanvas&&canvas.count()!=N)||save||fitBounds||multiLayer)throw 7;
 }else fill_n(renderTarget,canvas.count(),NAN);
 action(kOfxImageEffectActionBeginSequenceRender,&e,&arg);
 try{auto start=chrono::steady_clock::now();
 if(glActive)glctx.start(renderTarget);
 compute.begin(e);
 action(kOfxImageEffectActionRender,&e,&arg,nullptr,true);
 if(glActive)glctx.finish(renderTarget);
 compute.finish(renderTarget);
 logline("ms ",chrono::duration<double,milli>(chrono::steady_clock::now()-start).count());}
 catch(...){try{action(kOfxImageEffectActionEndSequenceRender,&e,&arg);}catch(...){}throw;}
 action(kOfxImageEffectActionEndSequenceRender,&e,&arg);
 if(temporal){logline("temporal fetch");throw 21;}
 if(directOutput){directWritten=true;return;}
 vector<float> out=canvas.deliver(dst);double diff=0,rgb=0,alpha=0,err=0;int bad=0;
 auto src=e.clips.find("Source");
 for(int j=0;j<N;j++){
 double x=out[j];
 if(!isfinite(x)){bad++;continue;}
 if(pass)diff=max(diff,abs(x-base[j]));
 if(src!=e.clips.end()&&src->second.f.size()>=N){
 double y=fp?src->second.f[j]:src->second.b[j]/255.f;
 (j%4==3?alpha:rgb)+=abs(x-y);
 }}
 if(save&&!pass)ofstream("output.f32",ios::binary).write((char*)out.data(),N*4);
 logline("pixels ",pass," ",bad," ",rgb/(N*3/4)," ",alpha/(N/4)," ",diff," ",err);
 if(bad||err>1e-6)throw 23;
 if(pattern=="wire"&&!save&&passes==1)sdkResult=move(out);
 else if(!pass)base=move(out);
 if(pass&&diff>1e-6)throw 24;
 }
}
void test(bool describeOnly){
 Effect desc;desc.labels(plugin->pluginIdentifier);desc.s(kOfxPropType,kOfxTypeImageEffect);
 for(auto k:{kOfxImageEffectPropSupportedContexts,kOfxImageEffectPropSupportedPixelDepths,kOfxImageEffectPropClipPreferencesSlaveParam,kOfxImageEffectPluginPropGrouping,kOfxImageEffectPluginRenderThreadSafety,kOfxPropPluginDescription})desc.add(k,eString,0);
 for(auto k:{kOfxImageEffectPluginPropSingleInstance,kOfxImageEffectPluginPropHostFrameThreading,kOfxImageEffectPluginPropFieldRenderTwiceAlways,kOfxImageEffectPropTemporalClipAccess,kOfxImageEffectPropSupportsTiles,kOfxImageEffectPropSupportsMultiResolution,kOfxImageEffectPropSupportsMultipleClipDepths,kOfxImageEffectPropSupportsMultipleClipPARs,kOfxImageEffectInstancePropSequentialRender,kOfxImageEffectPluginPropObsolete})desc.i(k,0);
 desc.i(kFnOfxImageEffectPropMultiPlanar,0);desc.i(kFnOfxImageEffectPropPassThroughComponents,0);
 desc.i(kFnOfxImageEffectPropViewAware,0);desc.i(kFnOfxImageEffectPropViewInvariance,0);
 desc.ptr(kOfxImageEffectPluginPropOverlayInteractV1,nullptr);
 desc.paramset.add("OfxPluginPropParamPageOrder",eString,0);
 desc.s(kOfxImageEffectPropCPURenderSupported,"true");
 for(auto k:backends)desc.s(k,"false");desc.add(kOfxOpenGLPropPixelDepth,eString,0);
 action(kOfxActionDescribe,&desc,nullptr,nullptr,true);
 for(auto k:backends)logline("backend ",k," ",desc.getStringProperty(k));
 for(auto s:contexts)if(desc.has(kOfxImageEffectPropSupportedContexts,s))logline("offered ",s);
 for(auto s:{kOfxBitDepthByte,kOfxBitDepthShort,kOfxBitDepthHalf,kOfxBitDepthFloat})
  if(desc.has(kOfxImageEffectPropSupportedPixelDepths,s))logline("depth ",s);
 string ctx;for(auto s:contexts)if(desc.has(kOfxImageEffectPropSupportedContexts,s)){ctx=s;break;}
 if(nativeCanvas==2){
   if(!desc.has(kOfxImageEffectPropSupportedContexts,kOfxImageEffectContextGenerator))throw 93;
   ctx=kOfxImageEffectContextGenerator;
 }
 if(ctx.empty())throw 20;
 compute.describe(desc,describeOnly);
 const auto glSupport=desc.getStringProperty(kOfxImageEffectPropOpenGLRenderSupported);
 logline("cpu_support ",desc.getStringProperty(kOfxImageEffectPropCPURenderSupported));
 if(!glRequested&&!computeMode&&!describeOnly&&(glSupport=="needed"||desc.getStringProperty(kOfxImageEffectPropCPURenderSupported)=="false"))throw 89;
 glActive=glRequested&&(glSupport=="true"||glSupport=="needed");
 if(glRequested&&!glActive&&!describeOnly)throw 71;
 bool fp=desc.has(kOfxImageEffectPropSupportedPixelDepths,kOfxBitDepthFloat);
 if(!fp)throw 7;
 logline("context ",ctx," ",fp?"float":"byte");
 Props in;in.s(kOfxImageEffectPropContext,ctx);desc.s(kOfxImageEffectPropContext,ctx);
 action(kOfxImageEffectActionDescribeInContext,&desc,&in,nullptr,true);
 logline("title ",hx(field(desc,kOfxPropLabel))," ",hx(field(desc,kOfxImageEffectPluginPropGrouping))," ",hx(field(desc,kOfxPropPluginDescription).substr(0,360))," ",desc.getIntProperty(kOfxImageEffectPluginPropObsolete)," ",desc.getIntProperty(kFnOfxImageEffectPropViewAware)," ",desc.getIntProperty(kFnOfxImageEffectPropViewInvariance));
 for(auto&[n,c]:desc.clips)logline("slot ",hx(n)," ",c.getIntProperty(kOfxImageClipPropOptional)," ",c.getIntProperty(kOfxImageEffectPropTemporalClipAccess)," ",c.has(kOfxImageEffectPropSupportedComponents,kOfxImageComponentRGBA)?4:1," ",hx(field(c,kOfxPropLabel)));
 if(logfout.is_open())for(auto&[n,p]:desc.params)metadata(p,n);
 logline("registered ",desc.params.size()," ",desc.clips.size());
 {
   logline("time ",desc.getIntProperty(kOfxImageEffectPropTemporalClipAccess)," ",desc.getIntProperty(kOfxImageEffectInstancePropSequentialRender));
   for(auto&[n,c]:desc.clips)logline("port ",n," ",c.getIntProperty(kOfxImageClipPropOptional)," ",c.getIntProperty(kOfxImageEffectPropTemporalClipAccess)," ",c.has(kOfxImageEffectPropSupportedComponents,kOfxImageComponentRGBA)," ",c.has(kOfxImageEffectPropSupportedComponents,kOfxImageComponentAlpha));
   map<string,int> counts;
   for(auto&[n,p]:desc.params)counts[p.getStringProperty(kOfxParamPropType)]++;
   for(auto&[n,count]:counts)logline("paramtype ",n," ",count);
   if(describeOnly)return;
 }
 if(pattern=="wire"&&!fp)throw 7;
 if(desc.getIntProperty(kOfxImageEffectInstancePropSequentialRender)==1)throw 21;
 Effect e(desc);
 e.s(kOfxPropType,kOfxTypeImageEffectInstance);e.ptr(kOfxPropInstanceData,nullptr);e.ptr(kOfxImageEffectPropPluginHandle,&desc);
 e.xy(kOfxImageEffectPropProjectSize,W,Y);e.xy(kOfxImageEffectPropProjectExtent,W,Y);e.xy(kOfxImageEffectPropProjectOffset,0,0);
 e.d(kOfxImageEffectPropProjectPixelAspectRatio,1);e.d(kOfxImageEffectPropFrameRate,24);e.d(kOfxImageEffectInstancePropEffectDuration,last);e.i(kOfxPropIsInteractive,0);
 prepareSamples();
 findLayers(e);int seed=1;for(auto&[n,c]:e.clips){

 initclip(c,n,n=="Source"?0:seed++,fp,fixedEnds.count(n)?1:frame);}
 for(auto&[n,p]:e.params)p.defaults();
 if(logfout.is_open())for(auto&[n,p]:e.params){
  if(p.kind!=eInt&&p.kind!=eDouble)continue;
  if(p.getIntProperty(kOfxParamPropSecret)||!p.getIntProperty(kOfxParamPropEnabled)||
     (p.getDimension(kOfxParamPropDefaultCoordinateSystem)&&p.getStringProperty(kOfxParamPropDefaultCoordinateSystem)==kOfxParamCoordinatesNormalised))logline("hidden ",n);
  if(p.kind==eDouble){
    stringstream range;range.precision(17);range<<"limits "<<n;
    for(int j=0;j<p.dim;j++)range<<" "<<p.getDoubleProperty(kOfxParamPropMin,j)<<" "<<p.getDoubleProperty(kOfxParamPropMax,j);
    logline(range.str());
  }
  stringstream line;line.precision(17);line<<"default "<<n<<" "<<p.getStringProperty(kOfxParamPropType);
  for(int j=0;j<p.dim;j++)line<<" "<<(p.kind==eInt?p.iv[j]:p.dv[j]);logline(line.str());
  if(p.getStringProperty(kOfxParamPropType)==kOfxParamTypeChoice){
   int z=p.getDimension(kOfxParamPropChoiceOption);
   for(int j=0;j<z;j++)logline("option ",n," ",j," ",p.getStringProperty(kOfxParamPropChoiceOption,j));}
 }
 if(!response.param.empty()){
   auto&p=e.params.at(response.param);
   auto l=lineOf((H)&p,response.lane);if(!l)throw 75;
   l->clear();p.bezierLane=response.lane;
   for(auto&seg:response.pieces)l->emplace_back(seg.a.x,seg.a.y);
   auto end=response.pieces.back().d;l->emplace_back(end.x,end.y);
 }
 // Non-interactive text is restored before creation, never interpreted as a live button/edit.
 for(auto&[n,v]:textValues){auto&p=e.params.at(n);if(p.kind!=eString)throw 61;p.sv=v;}
 action(kOfxActionCreateInstance,&e);
 try{
 for(auto&[n,v]:curves){
  if(v.size()!=4||v[0]>=v[2]||!e.params.count(n))throw 61;
  auto&p=e.params.at(n);if(p.kind!=eDouble)throw 61;
  p.keyed[v[0]]=vector<double>(p.dim,v[1]);p.keyed[v[2]]=vector<double>(p.dim,v[3]);p.i(kOfxParamPropIsAnimating,1);p.i(kOfxParamPropAnimates,1);
  settings[n]=vector<double>(p.dim,v[1]+(v[3]-v[1])*clamp((frame-v[0])/(v[2]-v[0]),0.,1.));
 }
 auto change=[&](const string&n,auto apply){
   Props arg;arg.d(kOfxPropTime,frame);arg.xy(kOfxImageEffectPropRenderScale,1,1);
   arg.s(kOfxPropName,n);arg.s(kOfxPropType,kOfxTypeParameter);arg.s(kOfxPropChangeReason,kOfxChangeUserEdited);
   action(kOfxActionBeginInstanceChanged,&e,&arg);apply();action(kOfxActionInstanceChanged,&e,&arg);action(kOfxActionEndInstanceChanged,&e,&arg);
 };
 // In a separate calibration case, model the user attaching a Source
 // clip. A saved SDK snapshot is already connected on CreateInstance and
 // must not get a spurious "user edit" at every evaluated frame.
 if(probeClip&&e.clips.count("Source")&&e.clips.at("Source").connected){
   Props arg;arg.d(kOfxPropTime,frame);arg.xy(kOfxImageEffectPropRenderScale,1,1);
   arg.s(kOfxPropName,"Source");arg.s(kOfxPropType,kOfxTypeClip);arg.s(kOfxPropChangeReason,kOfxChangeUserEdited);
   action(kOfxActionBeginInstanceChanged,&e,&arg);action(kOfxActionInstanceChanged,&e,&arg);action(kOfxActionEndInstanceChanged,&e,&arg);
   for(auto&[n,p]:e.params)if(p.kind==eInt&&p.dim==1)logline("connected_default ",hx(n)," ",p.iv[0]);
 }
 for(auto&[n,v]:ords){
  auto&p=e.params.at(n);
  change(n,[&]{for(auto&[id,x,y]:v)if(insertPoint((H)&p,id,x,y,false))throw 61;});
 }
 // Decide what changed against a single instance snapshot. A change callback
 // can set related parameters. Reapplying untouched defaults after that would
 // incorrectly undo the plugin's own edits (e.g. linked channel swatches).
 vector<pair<int,string>> edits;
 for(auto&[n,v]:settings){
  if(!e.params.count(n))throw 61;
  auto&p=e.params.at(n);if(p.dim!=v.size()||(p.kind!=eDouble&&p.kind!=eInt))throw 61;
  if(normalScale.count(n))for(int j=0;j<p.dim;j++)v[j]*=normalScale.at(n).at(j);
  bool changed=false;
  for(int j=0;j<p.dim;j++)changed|=p.kind==eDouble?float(p.dv[j])!=float(v[j]):p.iv[j]!=int(v[j]);
  if(changed)edits.emplace_back(p.order,n);
 }
 sort(edits.begin(),edits.end());
 for(auto&[rank,n]:edits){
  auto&p=e.params.at(n);auto&v=settings.at(n);
  change(n,[&]{
   // A previous choice callback may have generated a default animation.
   // The explicit, evaluated user value supersedes that default.
   if(!curves.count(n)&&!p.keyed.empty())deleteKeys((H)&p);
   for(int j=0;j<p.dim;j++){if(p.kind==eDouble)p.dv[j]=v[j];else p.iv[j]=int(v[j]);logline("set ",n," ",j," ",v[j]);}
  });
 }
 if(!button.empty()){
   if(field(e.params.at(button),kOfxParamPropType)!=kOfxParamTypePushButton)throw 61;
   change(button,[]{});
   for(auto&[n,p]:e.params)if(p.isCurve){
     for(auto&[channel,line]:p.lines)if(!line.empty()&&channel>=0&&channel<32){
       auto& result=results[n];result.resize(max(result.size(),size_t(channel+1)),NAN);
       double t=line.front().first+sampleLocation*(line.back().first-line.front().first);
       result[channel]=evaluate(line,t);logline("sample ",hx(n)," ",channel," ",line.size()," ",t," ",result[channel]);
     }
   }
   for(auto&[n,p]:e.params)if(p.kind==eDouble){
     for(auto&[at,v]:p.keyed){stringstream s;s.precision(17);s<<"keyed "<<hx(n)<<" "<<at;for(auto x:v)s<<" "<<x;logline(s.str());}
     if(!p.keyed.empty())results[n]=p.keyed.rbegin()->second;
   }
 }
 if(pluginError)throw 77;
 if(inspectUI&&logfout.is_open()){
   for(auto&[n,p]:e.params)if(p.kind==eDouble||p.kind==eInt)
     logline("ui ",hx(n)," ",hx(field(p,kOfxPropLabel))," ",p.getIntProperty(kOfxParamPropSecret)," ",p.getIntProperty(kOfxParamPropEnabled));
 }else if(glActive){
   if(e.getStringProperty(kOfxImageEffectPropOpenGLRenderSupported)=="false")throw 71;
   Props inGL,outGL;outGL.ptr(contextKey,nullptr);
   action(kOfxActionOpenGLContextAttached,&e,nullptr,&outGL);
   glState=outGL.getPointerProperty(contextKey);inGL.ptr(contextKey,glState);
   try{run(e,fp);}
   catch(...){try{action(kOfxActionOpenGLContextDetached,&e,&inGL);}catch(...){}throw;}
   action(kOfxActionOpenGLContextDetached,&e,&inGL);
 }else run(e,fp);}catch(...){try{action(kOfxActionDestroyInstance,&e);}catch(...){}throw;}
 action(kOfxActionDestroyInstance,&e);
}
void jobstats(HANDLE job,HANDLE port){
 if(!job||!port)return;
 DWORD msg;ULONG_PTR key;LPOVERLAPPED ov;
 int children=0,memory=0;
 while(GetQueuedCompletionStatus(port,&msg,&key,&ov,0)){
  if(msg==JOB_OBJECT_MSG_ACTIVE_PROCESS_LIMIT)children++;
  if(msg==JOB_OBJECT_MSG_PROCESS_MEMORY_LIMIT)memory++;
 }
 JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
 if(QueryInformationJobObject(job,JobObjectExtendedLimitInformation,&limits,sizeof limits,nullptr))
   logline("jobstats ",children," ",memory," ",limits.PeakProcessMemoryUsed);
}
#ifndef QX_WORKER
int wmain(int argc,wchar_t**argv){
 if(argc==2&&!wcscmp(argv[1],L"--noop"))return 0;
 if(argc!=4&&argc!=5)return 80;SetErrorMode(SEM_FAILCRITICALERRORS|SEM_NOGPFAULTERRORBOX|SEM_NOOPENFILEERRORBOX);
 logfout.open(argv[3]);logfout.precision(12);if(!logfout)return 81;
 HANDLE job=CreateJobObjectW(nullptr,nullptr);
 HANDLE port=CreateIoCompletionPort(INVALID_HANDLE_VALUE,nullptr,0,1);
 monitorJob=job;monitorPort=port;
 JOBOBJECT_ASSOCIATE_COMPLETION_PORT cp{job,port};
 if(!port||!SetInformationJobObject(job,JobObjectAssociateCompletionPortInformation,&cp,sizeof cp))return 86;
 bool control=!wcscmp(argv[1],L"--control");
 bool allow=control&&!wcscmp(argv[2],L"1");
 JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
 limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_ACTIVE_PROCESS|JOB_OBJECT_LIMIT_PROCESS_MEMORY|JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
 limits.BasicLimitInformation.ActiveProcessLimit=allow?2:1;
 limits.ProcessMemoryLimit=1536ull*1024*1024;
 if(!job||!SetInformationJobObject(job,JobObjectExtendedLimitInformation,&limits,sizeof limits)||!AssignProcessToJobObject(job,GetCurrentProcess())){logline("job_error ",GetLastError());return 86;}
 logline("job 1536MiB child_limit=",int(allow));
 if(control){
   wchar_t folder[MAX_PATH],env[MAX_PATH];
   for(int id:{CSIDL_APPDATA,CSIDL_LOCAL_APPDATA,CSIDL_PROFILE}){
    auto var=id==CSIDL_APPDATA?L"APPDATA":id==CSIDL_PROFILE?L"USERPROFILE":L"LOCALAPPDATA";
    auto n=GetEnvironmentVariableW(var,env,MAX_PATH);
    if(n&&n<MAX_PATH&&SUCCEEDED(SHGetFolderPathW(nullptr,id|CSIDL_FLAG_DONT_VERIFY,nullptr,0,folder)))
     logline("folder_matches_env ",id," ",int(!_wcsicmp(folder,env)));
   }
   wchar_t self[32768]={},cmd[]=L"probe.exe --noop";
   if(!GetModuleFileNameW(nullptr,self,32768))return 87;
   STARTUPINFOW si{sizeof(si)}; PROCESS_INFORMATION pi{};
   BOOL ok=CreateProcessW(self,cmd,nullptr,nullptr,FALSE,CREATE_NO_WINDOW,nullptr,nullptr,&si,&pi);
   DWORD error=ok?0:GetLastError(),rc=99;
   if(ok){
    WaitForSingleObject(pi.hProcess,3000);GetExitCodeProcess(pi.hProcess,&rc);
    CloseHandle(pi.hThread);CloseHandle(pi.hProcess);
   }
   logline("child ",ok," ",error," ",rc);
   jobstats(job,port);return (allow?(ok&&rc==0):!ok)?0:88;
 }
 try{configure();}catch(...){return 62;}Props host;try{setup(host);}catch(int e){logline("init_failure ",e);return e;}OfxHost h={host.getHandle(),fetch};
 int idx=_wtoi(argv[2]);logline("loading");
 HMODULE lib=LoadLibraryExW(argv[1],nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_SYSTEM32);
 if(!lib){logline("loader_error ",GetLastError());return 82;}
 logline("loaded");
 auto count=(decltype(&OfxGetNumberOfPlugins))GetProcAddress(lib,"OfxGetNumberOfPlugins");
 auto get=(decltype(&OfxGetPlugin))GetProcAddress(lib,"OfxGetPlugin");
 auto set=(decltype(&OfxSetHost))GetProcAddress(lib,"OfxSetHost");
 if(!count||!get)return 83;if(set&&set(&h))return 84;
 int num=count();logline("count ",num);if(num<0||num>4096||idx>=num)return 85;
 int rc=0;
 try{
 for(int j=idx<0?0:idx;j<(idx<0?num:idx+1);j++){
 plugin=get(j);if(!plugin||!plugin->pluginIdentifier)throw 9;
 logline("plugin ",j," ",plugin->pluginIdentifier," ",plugin->pluginVersionMajor,".",plugin->pluginVersionMinor);
 if(idx<0)continue;
 if(strcmp(plugin->pluginApi,kOfxImageEffectPluginApi)||plugin->apiVersion!=1)throw 5;
 plugin->setHost(&h);action(kOfxActionLoad);
 try{test(argc==5);}catch(...){try{action(kOfxActionUnload);}catch(...){}throw;}
 action(kOfxActionUnload);
 }}catch(int r){rc=r;}catch(...){rc=90;}
 logline("result ",rc);FreeLibrary(lib);jobstats(job,port);logline("closed");return rc;
}
#endif
