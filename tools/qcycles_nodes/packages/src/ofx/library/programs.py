# SPDX-License-Identifier: GPL-3.0-or-later
"""Original local GLSL presets. Uniforms are OpenFX Shadertoy controls.
The same source can be selected on the GL and OSMesa nodes."""
UNIFORMS=[
    ('qxAmount','Amount',1.,0.,1.,'在原图和着色器结果之间混合。'),
    ('qxExposure','Exposure',0.,-12.,12.,'曝光补偿，单位为档。'),
    ('qxContrast','Contrast',1.,-4.,8.,'以线性 0.18 为中心调整对比度。'),
    ('qxSaturation','Saturation',1.,-4.,8.,'线性色彩饱和度，0 为灰阶。'),
    ('qxRadius','Radius',6.,0.,256.,'半径或像素块大小，以输入像素计。'),
    ('qxAngle','Angle',0.,-3600.,3600.,'方向角，单位为度。'),
    ('qxThreshold','Threshold',.65,-16.,32.,'线性亮度阈值。'),
    ('qxGain','Gain',.8,-8.,16.,'效果强度。')
]
PROGRAMS=[
    ('曝光与对比度',('qxExposure','qxContrast','qxSaturation'),'''
        vec3 adjusted=(a.rgb*exp2(qxExposure)-vec3(.18*a.a))*qxContrast+vec3(.18*a.a);
        v.rgb=mix(vec3(dot(adjusted,luma)),adjusted,qxSaturation);
    '''),
    ('柔光辉光',('qxRadius','qxThreshold','qxGain'),'''
        vec3 bloom=vec3(0.);
        for (int y=-2;y<=2;y++){
          for (int x=-2;x<=2;x++){
            vec2 pos=vec2(float(x),float(y));
            vec4 tap=texture2D(iChannel0,t+px*pos*(qxRadius*.5));
            float bright=max(0.,dot(tap.rgb,luma)-qxThreshold*max(tap.a,0.));
            float weight=(3.-abs(pos.x))*(3.-abs(pos.y));
            bloom+=tap.rgb*(bright/max(1.e-6,dot(tap.rgb,luma)))*weight;
          }
        }
        v.rgb+=bloom*(qxGain/81.);
    '''),
    ('像素化',('qxRadius',),'''
        float side=max(1.,floor(qxRadius+.5));
        vec2 coord=clamp((floor(uv/side)+.5)*side,vec2(.5),iResolution.xy-vec2(.5));
        v=texture2D(iChannel0,coord*px);
    '''),
    ('方向模糊',('qxAngle','qxRadius'),'''
        float angle=radians(qxAngle);
        vec2 stepPx=vec2(cos(angle),sin(angle))*px*(qxRadius/4.);
        vec4 sum=vec4(0.);
        for(int i=-4;i<=4;i++)sum+=texture2D(iChannel0,t+stepPx*float(i));
        v=sum/9.;
    '''),
    ('细节锐化',('qxRadius','qxGain'),'''
        vec2 xoff=vec2(qxRadius*px.x,0.);
        vec2 yoff=vec2(0.,qxRadius*px.y);
        vec3 average=(texture2D(iChannel0,t+xoff).rgb+texture2D(iChannel0,t-xoff).rgb+
             texture2D(iChannel0,t+yoff).rgb+texture2D(iChannel0,t-yoff).rgb)*.25;
        v.rgb=a.rgb+qxGain*(a.rgb-average);
    '''),
    ('亮度遮罩',('qxThreshold','qxGain'),'''
        float lum=dot(a.rgb,luma);
        float factor=clamp((lum-qxThreshold*a.a)*qxGain,0.,1.);
        v=vec4(factor);
    '''),
    ('通道位移',('qxAngle','qxRadius'),'''
        float angle=radians(qxAngle);
        vec2 offset=vec2(cos(angle),sin(angle))*px*qxRadius;
        v.r=texture2D(iChannel0,t-offset).r;
        v.b=texture2D(iChannel0,t+offset).b;
    ''')]
def named_programs():
    out={}
    for title,keys,body in PROGRAMS:
        code=''.join('uniform float '+k+'; 'for k in ('qxAmount',*keys))
        code+='void mainImage(out vec4 c, in vec2 uv) { vec2 px=1./iResolution.xy; vec2 t=uv/iResolution.xy; vec4 a=texture2D(iChannel0,t); vec4 v=a; const vec3 luma=vec3(.2126,.7152,.0722); '
        code+=' '.join(body.split())+' c=mix(a,v,qxAmount); }'
        out[title]={'imageShaderSource':code}
    return out
def link_params(p):
    return {f'paramName{i}':k for i,(k,*_) in enumerate(UNIFORMS)}
def add_custom(p,preset):
    p['presets'].append(dict(preset,**link_params(p)))
    p['program_fields'].append([key for key,*_ in UNIFORMS if key in preset['imageShaderSource']])
