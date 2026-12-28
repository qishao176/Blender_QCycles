// SPDX-License-Identifier: GPL-3.0-or-later
// Scalar and vector double animation owned by this OFX instance. SDK socket
// inputs are snapshots. They never imply an upstream timeline callback.
static double sampleDouble(const Param&p,double t,int j){
 if(p.keyed.empty())return p.dv[j];
 auto b=p.keyed.lower_bound(t);
 if(b==p.keyed.end())return p.keyed.rbegin()->second[j];
 if(b==p.keyed.begin()||t==b->first)return b->second[j];
 auto a=prev(b);
 double u=(t-a->first)/(b->first-a->first);
 return (1.-u)*a->second[j]+u*b->second[j];
}
static int readValue(Param&p,double t,va_list a){
 if(p.kind!=eDouble||p.keyed.empty())return p.transfer(a,false);
 if(!isfinite(t))return kOfxStatErrValue;
 for(int i=0;i<p.dim;i++)*va_arg(a,double*)=sampleDouble(p,t,i);
 logline("linearSample ",t," ",sampleDouble(p,t,0));
 return kOfxStatOK;
}
static int getv(H h,...){
 if(!h)return kOfxStatErrBadHandle;
 va_list a;va_start(a,h);int r=readValue(*(Param*)h,frame,a);va_end(a);return r;
}
static int gett(H h,double t,...){
 if(!h)return kOfxStatErrBadHandle;
 va_list a;va_start(a,t);int r=readValue(*(Param*)h,t,a);va_end(a);return r;
}
static int setv(H h,...){
 if(!h)return kOfxStatErrBadHandle;
 auto&p=*(Param*)h;
 va_list a;va_start(a,h);int r=p.transfer(a,true);va_end(a);
 if(!r&&p.kind==eDouble&&!p.keyed.empty())p.keyed[frame]=vector<double>(p.dv,p.dv+p.dim);
 return r;
}
static int sett(H h,double t,...){
 if(!h)return kOfxStatErrBadHandle;
 auto&p=*(Param*)h;
 if(!isfinite(t)||p.kind!=eDouble||(p.keyed.size()>=128&&!p.keyed.count(t)))return kOfxStatErrUnsupported;
 va_list a;va_start(a,t);auto&v=p.keyed[t];v.resize(p.dim);
 for(double&x:v)x=va_arg(a,double);
 va_end(a);p.i(kOfxParamPropIsAnimating,1);return 0;
}
static int derivative(H h,double t,...){
 if(!h)return kOfxStatErrBadHandle;
 auto&p=*(Param*)h;if(p.kind!=eDouble||!isfinite(t))return kOfxStatErrUnsupported;
 auto b=p.keyed.upper_bound(t);
 va_list va;va_start(va,t);
 for(int j=0;j<p.dim;j++){
  double d=0;
  if(b!=p.keyed.end()&&b!=p.keyed.begin()){
   auto a=prev(b);d=(b->second[j]-a->second[j])/(b->first-a->first);
  }
  *va_arg(va,double*)=d;
 }
 va_end(va);return 0;
}
static int integral(H h,double a,double b,...){
 if(!h)return kOfxStatErrBadHandle;
 auto&p=*(Param*)h;if(p.kind!=eDouble||!isfinite(a)||!isfinite(b))return kOfxStatErrUnsupported;
 va_list va;va_start(va,b);
 for(int j=0;j<p.dim;j++){
  double area=0,at=min(a,b),end=max(a,b),v=sampleDouble(p,at,j);
  for(auto it=p.keyed.upper_bound(at);it!=p.keyed.end()&&it->first<end;++it){
   area+=(v+it->second[j])*.5*(it->first-at);v=it->second[j];at=it->first;
  }
  area+=(v+sampleDouble(p,end,j))*.5*(end-at);
  *va_arg(va,double*)=a>b?-area:area;
 }
 va_end(va);logline(p.keyed.empty()?"constant_integral ":"linear_integral ",a," ",b);return 0;
}
static int numKeys(H h,unsigned*n){
 if(!h||!n)return kOfxStatErrBadHandle;
 *n=unsigned(((Param*)h)->keyed.size());return 0;
}
static int keyTime(H h,unsigned n,double*t){
 if(!h||!t)return kOfxStatErrBadHandle;
 auto&keys=((Param*)h)->keyed;if(n>=keys.size())return kOfxStatErrBadIndex;
 *t=next(keys.begin(),n)->first;return 0;
}
static int keyIndex(H h,double t,int direction,int*index){
 if(!h||!index)return kOfxStatErrBadHandle;
 *index=-1;if(!isfinite(t))return kOfxStatErrValue;
 auto&keys=((Param*)h)->keyed;
 auto it=direction>0?keys.upper_bound(t):keys.lower_bound(direction? t:t-1e-7);
 if(direction<0){if(it==keys.begin())return kOfxStatFailed;--it;}
 if(it==keys.end()||(!direction&&abs(it->first-t)>1e-7))return kOfxStatFailed;
 *index=int(distance(keys.begin(),it));return 0;
}
static int deleteKeys(H h){
 if(!h)return kOfxStatErrBadHandle;
 auto&p=*(Param*)h;p.keyed.clear();p.i(kOfxParamPropIsAnimating,0);return 0;
}
static int deleteKey(H h,double t){
 if(!h)return kOfxStatErrBadHandle;
 auto&p=*(Param*)h;
 if(!p.keyed.erase(t))return kOfxStatErrBadIndex;
 if(p.keyed.empty())p.i(kOfxParamPropIsAnimating,0);
 return 0;
}
