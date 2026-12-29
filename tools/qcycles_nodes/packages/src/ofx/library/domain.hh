// SPDX-License-Identifier: GPL-3.0-or-later
// Native canvas effects retain their RoD with integer pixel coordinates.
// The fixed-output profiles below keep their original optional fit policy.
#include "canvas_actions.hh"
struct Canvas{
 int w=W,h=Y,channels=4;
 size_t count()const{return size_t(w)*h*channels;}
 void native(Effect&e,Clip&dst,Props&arg,Props&pref){
   if(!approveCanvas||fitBounds||multiLayer||honorIdentity||glActive||computeMode||
      pref.getDoubleProperty("OfxImageClipPropPAR_Output")!=1.)throw 91;
   channels=rgbOutput?3:4;
   outputBox=planCanvas(e,dst,arg,channels);
   w=int(outputBox.w);h=int(outputBox.h);
   // Grant the plugin writable private memory only after host admission.
   directOutput=approveCanvas(outputBox);
   if(!directOutput)throw 78;
   dst.img.ptr(kOfxImagePropData,directOutput);
 }
 void prepare(Effect&e,Clip&dst,Props&arg){
   channels=dst.getStringProperty(kOfxImageEffectPropComponents)==kOfxImageComponentRGB?3:4;
   if(!fitBounds&&!logfout.is_open())return;
   if(!fitBounds&&glActive)return;
   Props result;
   result.d(kOfxImageEffectPropRegionOfDefinition,W,2);result.d(kOfxImageEffectPropRegionOfDefinition,Y,3);
   int status=plugin->mainEntry(kOfxImageEffectActionGetRegionOfDefinition,&e,arg.getHandle(),result.getHandle());
   double box[4]{};
   for(int i=0;i<4;i++)box[i]=result.getDoubleProperty(kOfxImageEffectPropRegionOfDefinition,i);
   logline("rod ",status," ",box[0]," ",box[1]," ",box[2]," ",box[3]);
   if(!fitBounds||status==kOfxStatReplyDefault)return;
   if(status!=0||glActive)throw 78;
   for(double x:box)if(!isfinite(x)||abs(x)>1e6)throw 78;
   int rect[]={int(floor(box[0])),int(floor(box[1])),int(ceil(box[2])),int(ceil(box[3]))};
   w=rect[2]-rect[0];h=rect[3]-rect[1];
   if(w<=0||h<=0||w>8192||h>8192||uint64_t(w)*h>2ull*3840*2160)throw 78;
   for(int i=0;i<4;i++){
     arg.i(kOfxImageEffectPropRenderWindow,rect[i],i);
     dst.img.i(kOfxImagePropBounds,rect[i],i);dst.img.i(kOfxImagePropRegionOfDefinition,rect[i],i);
     dst.i("OfxImageClipPropFormat",rect[i],i);
   }
   dst.img.i(kOfxImagePropRowBytes,w*channels*4);
   dst.f.assign(count()+16,0.f);dst.img.ptr(kOfxImagePropData,dst.f.data());
 }
 vector<float> deliver(const Clip&dst)const{
   const auto&a=dst.f;
   if(a.size()!=count()+16||any_of(a.end()-16,a.end(),[](float x){return x!=0.f;}))throw 22;
   if(any_of(a.begin(),a.end()-16,[](float x){return !isfinite(x);}))throw 23;
   if(w==W&&h==Y&&channels==4)return {a.begin(),a.end()-16};
   vector<float> out(N);
   double sx=double(w)/W,sy=double(h)/Y;
   if(fitBounds==2)sx=sy=max(sx,sy);
   for(int y=0;y<Y;y++){
     double yy=(y+.5-Y*.5)*sy+h*.5-.5;
     if(yy<-.5||yy>=h-.5)continue;
     yy=clamp(yy,0.,double(h-1));
     int y0=int(yy),y1=min(h-1,y0+1);double dy=yy-y0;
     for(int x=0;x<W;x++){
       double xx=(x+.5-W*.5)*sx+w*.5-.5;
       if(xx<-.5||xx>=w-.5)continue;
       xx=clamp(xx,0.,double(w-1));
       int x0=int(xx),x1=min(w-1,x0+1);double dx=xx-x0;
       float*o=out.data()+4*(y*W+x);
       for(int j=0;j<channels;j++){
         auto pix=[&](int px,int py)->double{return a[(py*w+px)*channels+j];};
         o[j]=float((1-dy)*((1-dx)*pix(x0,y0)+dx*pix(x1,y0))+dy*((1-dx)*pix(x0,y1)+dx*pix(x1,y1)));
       }
       if(channels==3)o[3]=1;
     }
   }
   return out;
 }
};
