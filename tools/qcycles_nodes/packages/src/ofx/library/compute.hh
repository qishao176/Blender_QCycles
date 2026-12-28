// SPDX-License-Identifier: GPL-3.0-or-later
// Optional CUDA driver / OpenCL ICD. This translation unit has no import
// dependency on either runtime. Pointers remain inside the OFX executable.
namespace qxgpu {
#define QSTR2(x) #x
#define QSTR(x) QSTR2(x)
#define DECLARE(x) decltype(&::x) api_##x=nullptr
#define RESOLVE(x) api_##x=reinterpret_cast<decltype(api_##x)>(GetProcAddress(lib,QSTR(x)));if(!api_##x)throw 81
struct CUDAContext {
 HMODULE lib=nullptr;
 CUdevice dev=0;
 CUcontext ctx=nullptr;
 CUstream stream=nullptr;
 CUevent start=nullptr,end=nullptr;
 DECLARE(cuInit); DECLARE(cuDeviceGet); DECLARE(cuDeviceGetName);
 DECLARE(cuDevicePrimaryCtxRetain); DECLARE(cuDevicePrimaryCtxRelease);
 DECLARE(cuCtxSetCurrent); DECLARE(cuCtxSynchronize); DECLARE(cuCtxGetCurrent);
 DECLARE(cuStreamCreate); DECLARE(cuStreamDestroy);
 DECLARE(cuMemAlloc); DECLARE(cuMemFree);
 DECLARE(cuMemcpyDtoH); DECLARE(cuMemcpyHtoD); DECLARE(cuMemsetD32);
 DECLARE(cuEventCreate); DECLARE(cuEventRecord); DECLARE(cuEventDestroy);
 DECLARE(cuEventSynchronize); DECLARE(cuEventElapsedTime);
 static void check(CUresult code){
  if(code==CUDA_SUCCESS)return;
  logline("cuda_status ",int(code));throw code==CUDA_ERROR_OUT_OF_MEMORY?kOfxStatGPUOutOfMemory:85;
 }
 void init(){
  if(ctx)return;
  lib=LoadLibraryExW(L"nvcuda.dll",nullptr,LOAD_LIBRARY_SEARCH_SYSTEM32);
  if(!lib)throw 81;
  RESOLVE(cuInit);RESOLVE(cuDeviceGet);RESOLVE(cuDeviceGetName);
  RESOLVE(cuDevicePrimaryCtxRetain);RESOLVE(cuDevicePrimaryCtxRelease);
  RESOLVE(cuCtxSetCurrent);RESOLVE(cuCtxSynchronize);RESOLVE(cuCtxGetCurrent);
  RESOLVE(cuStreamCreate);RESOLVE(cuStreamDestroy);RESOLVE(cuMemAlloc);RESOLVE(cuMemFree);
  RESOLVE(cuMemcpyDtoH);RESOLVE(cuMemcpyHtoD);RESOLVE(cuMemsetD32);
  RESOLVE(cuEventCreate);RESOLVE(cuEventRecord);RESOLVE(cuEventDestroy);
  RESOLVE(cuEventSynchronize);RESOLVE(cuEventElapsedTime);
  check(api_cuInit(0));check(api_cuDeviceGet(&dev,0));
  char name[256]{};check(api_cuDeviceGetName(name,255,dev));
  check(api_cuDevicePrimaryCtxRetain(&ctx,dev));check(api_cuCtxSetCurrent(ctx));
  check(api_cuStreamCreate(&stream,CU_STREAM_DEFAULT));
  check(api_cuEventCreate(&start,0));check(api_cuEventCreate(&end,0));
  renderer="CUDA "+string(name);logline("gpu_device ",renderer);
 }
 void current(){
  CUcontext c=nullptr;check(api_cuCtxGetCurrent(&c));if(c!=ctx)throw 85;
 }
 void *alloc(size_t bytes){
  CUdeviceptr ptr=0;check(api_cuMemAlloc(&ptr,bytes));return (void*)ptr;
 }
 void upload(void*mem,const void*host,size_t bytes){
  check(api_cuMemcpyHtoD((CUdeviceptr)mem,host,bytes));
 }
 void poison(void*mem,size_t bytes){check(api_cuMemsetD32((CUdeviceptr)mem,0x7fc00000u,bytes/4));}
 void read(void*mem,void*host,size_t bytes){check(api_cuMemcpyDtoH(host,(CUdeviceptr)mem,bytes));}
 void release(void*mem){if(mem)api_cuMemFree((CUdeviceptr)mem);}
 void begin(bool queued){
  current();check(api_cuEventRecord(start,queued?stream:nullptr));
 }
 uint64_t finish(bool queued){
  current();
  if(!queued)check(api_cuCtxSynchronize());
  check(api_cuEventRecord(end,queued?stream:nullptr));
  check(api_cuEventSynchronize(end));
  float ms=0;check(api_cuEventElapsedTime(&ms,start,end));
  if(!isfinite(ms)||ms<0)throw 85;
  return uint64_t(ms*1000000.);
 }
 ~CUDAContext(){
  if(ctx){
   api_cuCtxSetCurrent(ctx);if(start)api_cuEventDestroy(start);if(end)api_cuEventDestroy(end);
   if(stream)api_cuStreamDestroy(stream);
   api_cuCtxSetCurrent(nullptr);api_cuDevicePrimaryCtxRelease(dev);
  }
  if(lib)FreeLibrary(lib);
 }
};
struct CLContext {
 HMODULE lib=nullptr;
 cl_context ctx=nullptr;
 cl_device_id dev=nullptr;
 cl_command_queue queue=nullptr;
 cl_event start=nullptr,end=nullptr;
 DECLARE(clGetPlatformIDs);DECLARE(clGetDeviceIDs);DECLARE(clGetDeviceInfo);
 DECLARE(clCreateContext);DECLARE(clReleaseContext);DECLARE(clCreateCommandQueue);DECLARE(clReleaseCommandQueue);
 DECLARE(clCreateBuffer);DECLARE(clCreateImage);DECLARE(clReleaseMemObject);
 DECLARE(clEnqueueWriteBuffer);DECLARE(clEnqueueReadBuffer);
 DECLARE(clEnqueueWriteImage);DECLARE(clEnqueueReadImage);
 DECLARE(clEnqueueMarkerWithWaitList);DECLARE(clGetEventProfilingInfo);DECLARE(clFinish);DECLARE(clReleaseEvent);
 static void check(cl_int code){
  if(code==CL_SUCCESS)return;
  logline("opencl_status ",int(code));
  throw (code==CL_MEM_OBJECT_ALLOCATION_FAILURE||code==CL_OUT_OF_HOST_MEMORY)?kOfxStatGPUOutOfMemory:86;
 }
 void init(bool image){
  if(ctx)return;
  lib=LoadLibraryExW(L"OpenCL.dll",nullptr,LOAD_LIBRARY_SEARCH_SYSTEM32);
  if(!lib)throw 81;
  RESOLVE(clGetPlatformIDs);RESOLVE(clGetDeviceIDs);RESOLVE(clGetDeviceInfo);
  RESOLVE(clCreateContext);RESOLVE(clReleaseContext);RESOLVE(clCreateCommandQueue);RESOLVE(clReleaseCommandQueue);
  RESOLVE(clCreateBuffer);RESOLVE(clCreateImage);RESOLVE(clReleaseMemObject);
  RESOLVE(clEnqueueWriteBuffer);RESOLVE(clEnqueueReadBuffer);
  RESOLVE(clEnqueueWriteImage);RESOLVE(clEnqueueReadImage);
  RESOLVE(clEnqueueMarkerWithWaitList);RESOLVE(clGetEventProfilingInfo);RESOLVE(clFinish);RESOLVE(clReleaseEvent);
  cl_uint count=0;check(api_clGetPlatformIDs(0,nullptr,&count));
  if(!count||count>128)throw 81;
  vector<cl_platform_id> platforms(count);check(api_clGetPlatformIDs(count,platforms.data(),nullptr));
  for(auto plat:platforms){
   cl_device_id pick=nullptr;
   if(api_clGetDeviceIDs(plat,CL_DEVICE_TYPE_GPU,1,&pick,nullptr)!=CL_SUCCESS||!pick)continue;
   cl_bool ok=CL_FALSE;
   if(image&&(api_clGetDeviceInfo(pick,CL_DEVICE_IMAGE_SUPPORT,sizeof(ok),&ok,nullptr)!=CL_SUCCESS||!ok))continue;
   dev=pick;break;
  }
  if(!dev)throw 81;
  char name[512]{};check(api_clGetDeviceInfo(dev,CL_DEVICE_NAME,sizeof(name)-1,name,nullptr));
  cl_int status=0;ctx=api_clCreateContext(nullptr,1,&dev,nullptr,nullptr,&status);check(status);
  if(!ctx)throw 81;
  queue=api_clCreateCommandQueue(ctx,dev,CL_QUEUE_PROFILING_ENABLE,&status);check(status);
  if(!queue)throw 81;
  renderer=string(image?"CL-Image ":"CL-Buffer ")+name;logline("gpu_device ",renderer);
 }
 void* alloc(size_t bytes,bool image){
  cl_int err=0;cl_mem obj=nullptr;
  if(image){
   cl_image_format fmt{CL_RGBA,CL_FLOAT};
   cl_image_desc desc{};desc.image_type=CL_MEM_OBJECT_IMAGE2D;desc.image_width=W;desc.image_height=Y;
   obj=api_clCreateImage(ctx,CL_MEM_READ_WRITE,&fmt,&desc,nullptr,&err);
  }else obj=api_clCreateBuffer(ctx,CL_MEM_READ_WRITE,bytes,nullptr,&err);
  check(err);if(!obj)throw 86;return obj;
 }
 void upload(void*mem,const void*host,size_t bytes,bool image){
  size_t o[3]{},r[3]{size_t(W),size_t(Y),1};
  if(image)check(api_clEnqueueWriteImage(queue,(cl_mem)mem,CL_TRUE,o,r,0,0,host,0,nullptr,nullptr));
  else check(api_clEnqueueWriteBuffer(queue,(cl_mem)mem,CL_TRUE,0,bytes,host,0,nullptr,nullptr));
 }
 void read(void*mem,void*host,size_t bytes,bool image){
  size_t o[3]{},r[3]{size_t(W),size_t(Y),1};
  if(image)check(api_clEnqueueReadImage(queue,(cl_mem)mem,CL_TRUE,o,r,0,0,host,0,nullptr,nullptr));
  else check(api_clEnqueueReadBuffer(queue,(cl_mem)mem,CL_TRUE,0,bytes,host,0,nullptr,nullptr));
 }
 void release(void*mem){if(mem)api_clReleaseMemObject((cl_mem)mem);}
 void begin(){check(api_clEnqueueMarkerWithWaitList(queue,0,nullptr,&start));}
 uint64_t finish(){
  check(api_clEnqueueMarkerWithWaitList(queue,0,nullptr,&end));check(api_clFinish(queue));
  cl_ulong a=0,b=0;
  check(api_clGetEventProfilingInfo(start,CL_PROFILING_COMMAND_END,sizeof(a),&a,nullptr));
  check(api_clGetEventProfilingInfo(end,CL_PROFILING_COMMAND_START,sizeof(b),&b,nullptr));
  api_clReleaseEvent(start);api_clReleaseEvent(end);start=end=nullptr;
  if(b<a)throw 86;
  return b-a;
 }
 ~CLContext(){
  if(start)api_clReleaseEvent(start);if(end)api_clReleaseEvent(end);
  if(queue)api_clReleaseCommandQueue(queue);if(ctx)api_clReleaseContext(ctx);
  if(lib)FreeLibrary(lib);
 }
};
#undef DECLARE
#undef RESOLVE
#undef QSTR
#undef QSTR2
} // qxgpu
// Image handles are render-local. A worker child may reuse the backing
// storage of one input and one output, each always overwritten. Uploading the
// ordinary inputs before scheduling the first event keeps transfer and
// dispatch timings separate. Additional views and frames are lazy.
struct Compute {
 qxgpu::CUDAContext cuda;
 qxgpu::CLContext cl;
 struct DeviceImage {
  Props properties;
  void* mem=nullptr;
  bool fetched=false,output=false;
  uint64_t bytes=0;
  explicit DeviceImage(const Props&p):properties(p){}
 };
 map<PS,unique_ptr<DeviceImage>> storage;
 bool stream=false,running=false;
 int problem=0;
 uint64_t total=0;
 DeviceImage *out=nullptr;
 struct Block{void* mem=nullptr;uint64_t bytes=0;};
 Block available[2];
 int cachedW=0,cachedH=0,cachedMode=0;
 unsigned reuseHits=0;
 bool reuse=false;
 void freeBlocks(){
  for(auto&b:available){
   if(b.mem){if(cachedMode==2)cuda.release(b.mem);else cl.release(b.mem);}
   b={};
  }
  cachedW=cachedH=cachedMode=0;
 }
 bool hasBlocks()const{return available[0].mem||available[1].mem;}
 void retainBlocks(){
  freeBlocks();
  if(!reuse||total>(256ull<<20))return;
  cachedW=W;cachedH=Y;cachedMode=computeMode;
  for(auto&pair:storage){
   auto&img=pair.second;
   if(!img||!img->mem)continue;
   auto&block=available[img->output?1:0];if(block.mem)continue;
   block={img->mem,img->bytes};img->mem=nullptr;
  }
 }
 bool isCUDA()const{return computeMode==2;}
 bool isImage()const{return computeMode==4;}
 const char*capability()const{
  return isCUDA()?kOfxImageEffectPropCudaRenderSupported:
   isImage()?kOfxImageEffectPropOpenCLSupported:kOfxImageEffectPropOpenCLRenderSupported;
 }
 void setup(Props&host){
  if(!computeMode)return;
  if(computeMode<2||computeMode>4||glRequested)throw 81;
  if(isCUDA()){
    cuda.init();host.s(kOfxImageEffectPropCudaStreamSupported,"true");
  }else cl.init(isImage());
  host.s(capability(),"true");
 }
 void describe(Props&desc,bool queryOnly){
  if(!computeMode)return;
  string v=desc.getStringProperty(capability());
  if(v!="true"&&v!="needed"){if(queryOnly)return;throw 87;}
  auto s=desc.getStringProperty(kOfxImageEffectPropCudaStreamSupported);
  stream=isCUDA()&&(s=="true"||s=="needed");
 }
 void args(Props&arg){
  if(!computeMode)return;
  if(isCUDA()){
   arg.i(kOfxImageEffectPropCudaEnabled,1);
   if(stream)arg.ptr(kOfxImageEffectPropCudaStream,cuda.stream);
  }else{
   arg.i(kOfxImageEffectPropOpenCLEnabled,1);
   arg.ptr(kOfxImageEffectPropOpenCLCommandQueue,cl.queue);
  }
 }
 DeviceImage* prepare(PS handle,bool output){
  auto it=storage.find(handle);if(it!=storage.end())return it->second.get();
  auto&src=*reinterpret_cast<Props*>(handle);
  const auto components=src.getStringProperty(kOfxImageEffectPropComponents);
  int ch=components==kOfxImageComponentRGBA?4:components==kOfxImageComponentAlpha?1:0;
  if(!ch||((isImage()||output)&&ch!=4)||src.getStringProperty(kOfxImageEffectPropPixelDepth)!=kOfxBitDepthFloat||
     src.getIntProperty(kOfxImagePropRowBytes)!=W*ch*4)throw 7;
  int bounds[4]{0,0,W,Y};
  for(int j=0;j<4;j++)if(src.getIntProperty(kOfxImagePropBounds,j)!=bounds[j])throw 7;
  auto pixels=src.getPointerProperty(kOfxImagePropData);if(!pixels)throw 7;
  auto size=uint64_t(W)*Y*ch*4;
  if(storage.size()>=128||total+size>1248ull*1024*1024)throw kOfxStatGPUOutOfMemory;
  auto*img=(storage[handle]=make_unique<DeviceImage>(src)).get();
  img->bytes=size;img->output=output;
  auto&spare=available[output?1:0];
  if(spare.mem&&spare.bytes==size){
   img->mem=spare.mem;spare={};++reuseHits;
  }else{
   if(spare.mem)freeBlocks();
   img->mem=isCUDA()?cuda.alloc(size):cl.alloc(size,isImage());
  }
  total+=size;
  if(isCUDA()&&output)cuda.poison(img->mem,size);
  else if(isCUDA())cuda.upload(img->mem,pixels,size);else cl.upload(img->mem,pixels,size,isImage());
  img->properties.setPointerProperty(kOfxImagePropData,isImage()?nullptr:img->mem);
  if(!isCUDA())img->properties.ptr(kOfxImageEffectPropOpenCLImage,isImage()?img->mem:nullptr);
  if(output){if(out)throw 88;out=img;}
  return img;
 }
 int fetch(PS*handle,bool output)noexcept{
  if(!running||!*handle)return 0;
  try{
   auto*img=prepare(*handle,output);
   if(!img->fetched){if(output)texturesOut++;else texturesIn++;img->fetched=true;}
   *handle=img->properties.getHandle();return 0;
  }catch(int code){problem=code;}catch(...){problem=88;}
  *handle=nullptr;return problem==kOfxStatGPUOutOfMemory?problem:kOfxStatFailed;
 }
 void clear(){
  running=false;
  for(auto&[k,img]:storage)if(img){if(isCUDA())cuda.release(img->mem);else cl.release(img->mem);}
  storage.clear();out=nullptr;total=0;
 }
 void begin(Effect&e){
  if(!computeMode)return;
  if(fitBounds||rgbOutput||multiLayer||honorIdentity)throw 7;
  problem=0;texturesIn=texturesOut=0;reuseHits=0;
#ifdef QX_WORKER
  reuse=!GetEnvironmentVariableW(L"QX_OFX_NO_REUSE",nullptr,0);
#endif
  if(!reuse||cachedW!=W||cachedH!=Y||cachedMode!=computeMode)freeBlocks();
  for(auto&[n,c]:e.clips)if(c.connected)prepare(c.img.getHandle(),n=="Output");
  if(!out)throw 88;
  if(isCUDA())cuda.begin(stream);else cl.begin();
  running=true;
 }
 void finish(float*host){
  if(!computeMode)return;
  running=false;
  if(problem)throw problem;
  if(!out||!out->fetched||texturesOut!=1)throw 88;
  elapsedNs=isCUDA()?cuda.finish(stream):cl.finish();
  if(isCUDA())cuda.read(out->mem,host,uint64_t(N)*4);else cl.read(out->mem,host,uint64_t(N)*4,isImage());
  logline("gpu_ns ",elapsedNs," resources ",texturesIn," ",texturesOut," explicit_cuda_stream ",stream);
  retainBlocks();clear();
 }
 ~Compute(){freeBlocks();clear();}
};
static Compute compute;
