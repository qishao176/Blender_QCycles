// SPDX-License-Identifier: GPL-3.0-or-later
// Finite named layers use the documented openfx-misc custom plane convention.
// No layer names, pointers or mutable host objects are read from a Blender file.
static string ofxPlane(const string&name,int channels){
 return "NatronOfxImageComponentsPlaneName_"+name+"_PlaneLabel_"+name+
   (channels==1?"_ChannelsLabel_Alpha_Channel_A":"_ChannelsLabel_RGBA_Channel_R_Channel_G_Channel_B_Channel_A");
}
struct NamedLayer{
 string clip,name,plane;int width;const float*data;
 unique_ptr<Props> image;
};
static vector<NamedLayer> layers;
static string selectedPlane;
static void findLayers(Effect&e){
 vector<pair<Sample,ImageRef>> primary;
 for(auto&[key,im]:inputs){
  auto&[id,t,v]=key;
  auto at=id.find("::");
  if(at==string::npos||t!=llround(frame*1000000.)||v)continue;
  string label=id.substr(at+2);if(label.empty())throw 79;
  auto clip=id.substr(0,at);
  auto&c=e.clips.at(clip);
  if(im.components==1&&!c.has(kOfxImageEffectPropSupportedComponents,kOfxImageComponentRGBA)
       &&c.has(kOfxImageEffectPropSupportedComponents,kOfxImageComponentAlpha)&&!inputs.count(sampleKey(clip,frame,v)))
     primary.emplace_back(sampleKey(clip,frame,v),im);
  layers.push_back({clip,label,ofxPlane(label,im.components),im.components,im.data,{}});
 }
 for(auto&rec:primary)if(!inputs.emplace(rec).second)throw 79;
}
static int layerImage(Clip*c,double t,int view,const char*plane,PS*p){
 if(t!=frame||view>0||!plane)return 1;
 if(c->name=="Output"&&!selectedPlane.empty()&&selectedPlane==plane){
  logline("plane_written ",plane);*p=c->img.getHandle();return 0;
 }
 for(auto&layer:layers)if(c->name==layer.clip&&layer.plane==plane){
   if(!layer.image){
    layer.image=make_unique<Props>(c->img);
    auto&im=*layer.image;
    im.ptr(kOfxImagePropData,(void*)layer.data);
    im.s(kOfxImageEffectPropComponents,layer.width==1?kOfxImageComponentAlpha:kOfxImageComponentRGBA);
    im.i(kOfxImagePropRowBytes,4*layer.width*W);
    im.s(kOfxImagePropUniqueIdentifier,c->name+"::"+layer.name);
   }
   *p=layer.image->getHandle();logline("layer_fetch ",c->name," ",layer.name);return 0;
 }
 logline("unavailable_layer ",plane);return kOfxStatFailed;
}
static void requestLayer(Effect&e,Props&arg,OfxPlugin*effect){
 if(!multiLayer)return;
 Props out;
 for(auto&[name,c]:e.clips)out.add((string(kFnOfxImageEffectActionGetClipComponentsPropString)+name).c_str(),eString,0);
 out.s(kFnOfxImageEffectPropPassThroughClip,"");out.d(kFnOfxImageEffectPropPassThroughTime,frame);out.i(kFnOfxImageEffectPropPassThroughView,renderView);
 auto status=effect->mainEntry(kFnOfxImageEffectActionGetClipComponents,&e,arg.getHandle(),out.getHandle());
 if(status!=0&&status!=14)throw 79;
 auto key=string(kFnOfxImageEffectActionGetClipComponentsPropString)+"Output";
 int n=out.getDimension(key.c_str());
 for(int i=0;i<n;i++)logline("layer_output ",out.getStringProperty(key.c_str(),i));
 if(!projectLayer){arg.s(kOfxImageEffectPropRenderPlanes,kFnOfxImagePlaneColour);return;}
 if(projectLayer>=n)throw 79;
 selectedPlane=out.getStringProperty(key.c_str(),projectLayer);
 arg.s(kOfxImageEffectPropRenderPlanes,selectedPlane);
}
