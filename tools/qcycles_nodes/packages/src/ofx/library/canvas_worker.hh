// SPDX-License-Identifier: GPL-3.0-or-later
// A single outstanding shape per serialized SDK worker. The child has a
// private copy of the inputs. No handle granted by Blender enters OFX.
struct PendingCanvas {
 Runner* held=nullptr;
 const Binding* binding=nullptr;
 uint64_t generation=0,request=0;
 DWORD pid=0;
 unsigned which=0;
 PixelBox output{};
 bool rgb=false;

 void cancel(){
   if(held){held->reset();held=nullptr;}
 }
 uint32_t failed(Reply&r,DWORD code,const char*detail=nullptr){
   cancel();
   if(code==108)return CpuOom;
   if(detail&&*detail&&(code==180||code==121)){
     sprintf_s(r.diagnostic,"OFX missing real input: %.144s",detail);
   }else explain(*binding,r,code);
   return ComputationFailed;
 }
 uint32_t describe(const Task&t,Reply&r,Section&in,Section&out,const Binding&b){
   const unsigned clips=unsigned(b.clips.size());
   const unsigned n=clips+unsigned(b.controls.size());
   const PixelBox project{t.header.reserved,t.reserved,0,0};
   if(t.header.opcode!=DescribeOutput||!n||t.column!=n+1||!t.header.request)return Unsupported;
   if(!project.valid()){
     strcpy_s(r.diagnostic,"OFX project exceeds canvas limits (8192 per side, 16588800 pixels).");
     return InvalidProgram;
   }
   if(project.area()!=t.count)return Unsupported;
   const size_t table=t.column*sizeof(SocketPlane);
   if(!in.map(FILE_MAP_READ,table))return MappingFailed;
   vector<SocketPlane> ports(t.column);
   memcpy(ports.data(),in.data,table);
   size_t offset=table,packed=0;
   for(unsigned i=0;i<n;i++){
     const auto&d=ports[i];
     bool clip=i<clips,image=d.shape==ImagePlane;
     const auto&name=clip?b.clips[i].socket:b.controls[i-clips].socket;
     unsigned width=clip?b.clips[i].width:b.controls[i-clips].width;
     const unsigned wire=clip?0:b.controls[i-clips].wire;
     if(!same(d.id,name.c_str())||d.type!=(wire?wire:width)||d.stride!=4*width||
        d.offset!=offset||d.access!=1||!valid_range(offset,d.count,d.stride,maxTransfer)||
        (image?(!clip||!d.count):(d.shape!=Single||d.count!=1)))return Unsupported;
     if(clip&&!image&&b.clips[i].required){
       sprintf_s(r.diagnostic,"OFX needs an image on %.39s",name.c_str());return InvalidProgram;
     }
     offset+=d.count*d.stride;
     if(image)packed+=d.count*d.stride;
   }
   const auto&tail=ports[n];
   if(!same(tail.id,"$domains")||tail.access!=1||tail.type!=ImageInfo||tail.shape!=ImagePlane||
      tail.stride!=sizeof(ImageDomain)||tail.count!=n||tail.offset!=offset)return Unsupported;
   if(!in.map(FILE_MAP_READ,offset+n*sizeof(ImageDomain))||
      !out.map(FILE_MAP_WRITE,sizeof(OutputShape)))return MappingFailed;
   const auto*src=static_cast<const char*>(in.data);
   const size_t total=sizeof(Payload)+packed;
   if(total>maxTransfer){
     strcpy_s(r.diagnostic,"Too many full-resolution OFX planes. Reduce size or disconnect optional clips.");
     return InvalidProgram;
   }
   PrivateJob job;
   if(!job.make(total))return MappingFailed;
   binding=&b;which=unsigned(&b-bindings.data());rgb=false;
   auto&q=*job.p;q.magic=stamp;q.which=which;q.purpose=1;
   q.w=project.w;q.h=project.h;
   auto*buffer=reinterpret_cast<float*>(job.p+1);
   bool first=true;
   for(unsigned i=0;i<n;i++){
     const auto&d=ports[i];
     ImageDomain info;
     memcpy(&info,src+offset+i*sizeof(info),sizeof(info));
     const auto*values=reinterpret_cast<const float*>(src+d.offset);
     if(d.shape==Single&&(info.width||info.height||info.x||info.y))return Unsupported;
     if(i<clips){
       q.image[i]=noImage;
       if(d.shape==Single)continue;
       auto&clip=q.domains[i];
       clip={info.width,info.height,info.x,info.y};
       if(!clip.valid()){
         sprintf_s(r.diagnostic,"OFX input %.39s exceeds canvas limits. Check resolution and position.",b.clips[i].socket.c_str());
         return InvalidProgram;
       }
       if(clip.area()!=d.count||
          (first&&(clip.x||clip.y||clip.w!=project.w||clip.h!=project.h)))return Unsupported;
       first=false;
       if(!copyFinite(buffer+q.inputs,values,d.count*d.type))return InvalidProgram;
       q.image[i]=q.inputs;q.inputs+=uint32_t(d.count*d.type);
     }else{
       auto&control=b.controls[i-clips];
       if(control.wire){
         // Preserve native i32 bytes through our private child mapping.
         // A MenuIndex is the exact, pinned OFX option ID.
         int32_t value;
         memcpy(&value,src+d.offset,sizeof(value));
         if((d.type==Boolean&&(value!=0&&value!=1))||
            value<control.lo[0]||value>control.hi[0]){
           sprintf_s(r.diagnostic,"OFX %.39s outside [%g, %g]",control.socket.c_str(),control.lo[0],control.hi[0]);
           return InvalidProgram;
         }
         memcpy(q.control[i-clips],&value,sizeof(value));
         if(control.mode==Rgb)rgb=value!=0;
         continue;
       }
       for(unsigned j=0;j<control.width;j++){
         float x=values[j];
         if(!isfinite(x)||x<float(control.lo[j])||x>float(control.hi[j])){
           sprintf_s(r.diagnostic,"OFX %.39s outside [%g, %g]",control.socket.c_str(),control.lo[j],control.hi[j]);
           return InvalidProgram;
         }
         q.control[i-clips][j]=x;
         if(control.mode==Rgb)rgb=x>=.5f;
       }
     }
   }
   if(q.inputs*4ull!=packed)return Unsupported;
   held=&pool.get(which,false,total);
   if(held->serial>=127)held->reset();
   DWORD rc=held->execute(job,pid,rgb);
   output=q.output;
   if(rc||q.done!=stamp||q.pid!=pid||!pid||!output.valid()||
      total+16*output.area()+guardFloats*4>maxTransfer||GetModuleHandleW(binaries.at(b.bundle).path.c_str()))
     return failed(r,rc?rc:178,q.trace);
   generation=t.header.generation;request=t.header.request;
   const OutputShape result{CanvasRGBA,output.w,output.h,uint32_t(output.x),uint32_t(output.y),0};
   memcpy(out.data,&result,sizeof(result));
   r.bytes=r.stride=sizeof(result);r.format=CanvasRGBA;r.count=1;r.access=2;
   return Ok;
 }

 uint32_t fill(const Task&t,Reply&r,Section&out){
   const size_t bytes=output.area()*16;
   if(!held||t.input||!t.output||t.source_size||t.release_event||t.session||t.tick||t.triangles||
      generation!=t.header.generation||request!=t.header.request||t.count!=bytes||
      !same(t.effect,binding->effect.c_str())){
     cancel();return Unsupported;
   }
   PrivateJob job;
   if(!out.map(FILE_MAP_WRITE,bytes)||!job.make(sizeof(Payload)+bytes+guardFloats*4)){
     cancel();return MappingFailed;
   }
   auto&q=*job.p;q.magic=stamp;q.which=which;q.purpose=2;q.output=output;
   auto*result=reinterpret_cast<float*>(job.p+1);
   fill_n(result,bytes/4,numeric_limits<float>::quiet_NaN());
   fill_n(result+bytes/4,guardFloats,guardWord);
   DWORD child=0,rc=held->execute(job,child,rgb,true);
   if(rc||q.done!=stamp||q.count!=bytes/4||child!=pid||q.pid!=pid)return failed(r,rc?rc:903,q.trace);
   if(!guardIntact(result+bytes/4))return failed(r,122);
   if(!copyFinite(static_cast<float*>(out.data),result,bytes/4))return failed(r,123);
   held=nullptr;
   r.bytes=bytes;r.count=bytes/4;r.stride=4;r.format=SocketPlanes;r.access=2;
   wchar_t trace[2]{};
   if(GetEnvironmentVariableW(L"QX_OFX_LAB_TRACE",trace,2)==1&&trace[0]==L'1'){
     sprintf_s(r.diagnostic,"WARNING OFX canvas %ux%u at %d,%d child %lu %.152s",
               output.w,output.h,output.x,output.y,pid,q.trace);
   }
   return Ok;
 }
};
static PendingCanvas pending;
