// SPDX-License-Identifier: GPL-3.0-or-later
// All coordinates here use the OFX canonical system at unit PAR and scale.
// A clip is a set of real, immutable samples. Metadata never invents a plane.
static PixelBox planCanvas(Effect&e,Clip&dst,Props&arg,int channels){
 auto invoke=[&](const char*name,Props&input,Props&output){
   int status=plugin->mainEntry(name,&e,input.getHandle(),output.getHandle());
   if(restricted)throw 115;
   if(temporal)throw 21;
   if(pluginError)throw 77;
   if(status!=kOfxStatOK&&status!=kOfxStatReplyDefault)throw 91;
   return status;
 };
 stringstream audit;audit.precision(8);
 const bool multi=e.getIntProperty(kOfxImageEffectPropSupportsMultiResolution)!=0;
 // The default is the source in Filter, or the project in Generator.
 // For General, extend the union to every connected mandatory input.
 double box[]={0.,0.,double(W),double(Y)};
 bool have=false;
 Props needed;
 for(auto&[name,c]:e.clips)if(name!="Output"){
   needed.xy(("OfxImageClipPropFrameRange_"+name).c_str(),frame,frame);
   if(!c.connected||(name!="Source"&&c.getIntProperty(kOfxImageClipPropOptional)))continue;
   OfxRectD b;
   if(fetchBounds((C)&c,frame,renderView,&b))throw 21;
   box[0]=have?min(box[0],b.x1):b.x1;box[1]=have?min(box[1],b.y1):b.y1;
   box[2]=have?max(box[2],b.x2):b.x2;box[3]=have?max(box[3],b.y2):b.y2;
   have=true;
 }
 // Sparse ranges stay sparse. Validate the exact supplied sample times in
 // every declared interval. Continuous ranges cannot be approximated by
 // interpolating two frames. The tested continuous plugin requests points.
 if(e.getIntProperty(kOfxImageEffectPropTemporalClipAccess)){
   int status=invoke(kOfxImageEffectActionGetFramesNeeded,arg,needed);
   audit<<"frames="<<status;
   for(auto&[name,c]:e.clips)if(name!="Output"&&c.connected){
     const string key="OfxImageClipPropFrameRange_"+name;
     int n=needed.getDimension(key.c_str());
     if(n<0||n%2||n>256)throw 91;
     audit<<" "<<name<<":";
     int budget=128;
     for(int i=0;i<n;i+=2){
       double a=needed.getDoubleProperty(key.c_str(),i),b=needed.getDoubleProperty(key.c_str(),i+1);
       if(!isfinite(a)||!isfinite(b)||a>b||abs(a)>1.e7||abs(b)>1.e7||b-a>128)throw 91;
       if(i)audit<<",";
       audit<<a;if(b!=a)audit<<".."<<b;
       if(a!=b&&(floor(a)!=a||floor(b)!=b))throw 91;
       for(double t=a;t<=b;++t){
         if(--budget<0)throw 91;
         if(!inputs.count(sampleKey(name,t,renderView))){
           missingSample(name,t,renderView);throw 80;
         }
       }
     }
   }
 }
 Props rod;
 for(int i=0;i<4;i++)rod.d(kOfxImageEffectPropRegionOfDefinition,box[i],i);
 int status=invoke(kOfxImageEffectActionGetRegionOfDefinition,arg,rod);
 audit<<" rod="<<status;
 if(status==kOfxStatOK){
   if(rod.getDimension(kOfxImageEffectPropRegionOfDefinition)!=4)throw 78;
   for(int i=0;i<4;i++)box[i]=rod.getDoubleProperty(kOfxImageEffectPropRegionOfDefinition,i);
 }
 for(double x:box)if(!isfinite(x)||abs(x)>16777216.)throw 78;
 if(box[2]<=box[0]||box[3]<=box[1])throw 78;
 const int rect[]={int(floor(box[0])),int(floor(box[1])),int(ceil(box[2])),int(ceil(box[3]))};
 PixelBox result{unsigned(rect[2]-rect[0]),unsigned(rect[3]-rect[1]),rect[0],rect[1]};
 if(!result.valid())throw 78;
 if(!multi){
   auto differs=[](PixelBox b){return b.x||b.y||b.w!=W||b.h!=Y;};
   if(differs(result))throw 92;
   for(auto&[key,s]:inputs)if(differs(s.box))throw 92;
 }
 outputBox=result;
 setBox(dst,result,channels);
 Props roiIn(arg),roiOut;
 for(int i=0;i<4;i++){
   arg.i(kOfxImageEffectPropRenderWindow,rect[i],i);
   roiIn.d(kOfxImageEffectPropRegionOfInterest,rect[i],i);
   for(auto&[name,c]:e.clips)if(name!="Output")
     roiOut.d(("OfxImageClipPropRoI_"+name).c_str(),rect[i],i);
 }
 // The host advertises no tiling. Supply the complete input (including its
 // real RoD), never crop/pad a source to the RoI or to another clip's size.
 status=invoke(kOfxImageEffectActionGetRegionsOfInterest,roiIn,roiOut);
 audit<<" roi="<<status;
 for(auto&[name,c]:e.clips)if(name!="Output"&&c.connected){
   const string key="OfxImageClipPropRoI_"+name;
   if(roiOut.getDimension(key.c_str())!=4)throw 91;
   audit<<" "<<name<<":";
   for(int i=0;i<4;i++){
     double edge=roiOut.getDoubleProperty(key.c_str(),i);
     if(!isfinite(edge))throw 91;
     audit<<(i?",":"")<<edge;
   }
 }
 requestTrace=audit.str();
 return result;
}
