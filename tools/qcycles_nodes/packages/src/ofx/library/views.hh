// SPDX-License-Identifier: GPL-3.0-or-later
// Public OpenFX extension ABI. Explicit views and named layers in the current job.
static void missingSample(const string&name,double t,int v){
 temporal=true;
 if(missingPlane.empty()){
   stringstream s;s.precision(12);s<<name<<" T"<<showpos<<t-frame<<noshowpos<<" (local "<<t<<", view "<<v<<")";
   missingPlane=s.str();
 }
}
// GetClipPreferences has no time argument. A non-temporal effect can
// query the format of its single current snapshot at a nominal time (often
// zero). This only answers metadata during that action. No image fetch or
// temporal query is remapped, and no substitute sample is ever created.
static bool staticPreferences=false;
int fetchBounds(C h,double t,int v,OfxRectD*r){
 if(!h||!r)return kOfxStatErrBadHandle;
 if(!nativeCanvas){*r={0,0,double(W),double(Y)};return kOfxStatOK;}
 auto*c=reinterpret_cast<Clip*>(h);
 if(staticPreferences&&isfinite(t)&&!c->getIntProperty(kOfxImageEffectPropTemporalClipAccess))t=frame;
 if(!c->connected||!isfinite(t)||t<1-1.e-7||t>last+1.e-7||v< -1||v>=viewCount)return kOfxStatFailed;
 if(v<0)v=renderView;
 PixelBox b=outputBox;
 if(c->name!="Output"){
   auto a=inputs.find(sampleKey(c->name,t,v));
   if(a==inputs.end()){missingSample(c->name,t,v);return kOfxStatFailed;}
   b=a->second.box;
 }
 if(!b.valid())return kOfxStatFailed;
 *r={double(b.x),double(b.y),double(b.x)+b.w,double(b.y)+b.h};return kOfxStatOK;
}
static int fetchHostView(C h,double t,int view,const char*plane,const OfxRectD*,PS*p){
 if(!p||!h)return kOfxStatErrBadHandle;
 *p=nullptr;auto*c=(Clip*)h;
 if(!c->connected)return 1;
 if(!plane||strcmp(plane,kFnOfxImagePlaneColour))return layerImage(c,t,view,plane,p);
 if(view==-1)view=renderView;
 if(view==1&&c->name!="Output"&&pattern=="wire"&&!inputs.count(sampleKey(c->name,frame,1))&&(c->name=="Left"||c->name=="Right"))view=0;
 if(!isfinite(t)||t<1-1e-7||t>last+1e-7||view<0||view>=viewCount){
   missingSample(c->name,t,view);logline("unavailable_frame ",t," view ",view);return 1;
 }
 logline("fetch ",c->name," ",t," view ",view);
 auto key=sampleKey(c->name,t,view);
 if(c->name=="Output"){
   if(t!=frame||view!=renderView){temporal=true;return 1;}
   if(nativeCanvas&&!directOutput)return kOfxStatFailed;
   *p=c->img.getHandle();return 0;
 }
 if(pattern=="wire"&&!inputs.count(key)){
   missingSample(c->name,t,view);logline("missing_plane ",c->name," ",t," view ",view);return 1;
 }
 if(t==c->atTime&&view==0){*p=c->img.getHandle();return 0;}
 if(pattern!="wire"&&floor(t)!=t&&pattern!="continuous"){temporal=true;return 1;}
 auto&f=sequence[key];
 if(!f){f=make_unique<Clip>(*c);initclip(*f,c->name,c->seed,c->fp,t,view);}
 *p=f->img.getHandle();return 0;
}
static int fetchView(C h,double t,int view,const char*plane,const OfxRectD*r,PS*p){
 int status=fetchHostView(h,t,view,plane,r,p);
 if(status||!compute.running)return status;
 return compute.fetch(p,((Clip*)h)->name=="Output");
}
int fetchFrame(C h,double t,const OfxRectD*r,PS*p){
 return fetchView(h,t,renderView,kFnOfxImagePlaneColour,r,p);
}
FnOfxImageEffectPlaneSuiteV2 viewSuite={
 fetchView,
 [](C h,double t,int v,OfxRectD*r)->int{
   if(v< -1||v>=viewCount||!r||!h||!((Clip*)h)->connected||t<1||t>last)return 1;
   return fetchBounds(h,t,v,r);},
 [](E,int v,const char**name)->int{
   if(!name||v<0||v>=viewCount)return 10;*name=v?"Right":"Left";return 0;},
 [](E,int*n)->int{if(!n)return 9;*n=viewCount;return 0;}
};
FnOfxImageEffectPlaneSuiteV1 viewSuite1={
 [](C h,double t,const char*p,const OfxRectD*r,PS*out)->int{return fetchView(h,t,renderView,p,r,out);}
};
