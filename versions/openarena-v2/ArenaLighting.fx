// External one-bounce lighting for OpenArena's fixed-function world pass.
// World units are Quake units. The scene and the history stay on the GPU.
uniform float4 Eye < hidden=true; >;
uniform float4 Right < hidden=true; >;
uniform float4 Up < hidden=true; >;
uniform float4 Forward < hidden=true; >;
uniform float4 Projection < hidden=true; >;
uniform float4 PriorEye < hidden=true; >;
uniform float4 PriorRight < hidden=true; >;
uniform float4 PriorUp < hidden=true; >;
uniform float4 PriorForward < hidden=true; >;
uniform float4 PriorProj < hidden=true; >;
uniform float4 State < hidden=true; >;  // camera valid, history valid, world color copied, frame
uniform float4 Modes < hidden=true; >;  // screen only, diagnostic display
uniform float GIAmount < ui_label="Diffuse bounce"; ui_type="slider"; ui_min=0.; ui_max=5.; > = 2.35;
uniform float AOAmount < ui_label="Contact occlusion"; ui_type="slider"; ui_min=0.; ui_max=1.; > = 0.70;
uniform float ReflectionAmount < ui_label="Glossy floor approximation"; ui_type="slider"; ui_min=0.; ui_max=1.; > = 0.65;

texture2D GameColor : COLOR;
texture2D GameDepth : DEPTH;
sampler2D ColorS { Texture=GameColor; MinFilter=POINT; MagFilter=POINT; };
sampler2D DepthS { Texture=GameDepth; MinFilter=POINT; MagFilter=POINT; };
texture2D PreHud { Width=BUFFER_WIDTH; Height=BUFFER_HEIGHT; Format=RGBA8; };
sampler2D WorldS { Texture=PreHud; MinFilter=POINT; MagFilter=POINT; };

#define ATLAS_W 512
#define ATLAS_H 256
#define HALF_W ((BUFFER_WIDTH+1)/2)
#define HALF_H ((BUFFER_HEIGHT+1)/2)
#define TEX(name,w,h) texture2D name { Width=w; Height=h; Format=RGBA16F; };
#define NEAREST(name,tex) sampler2D name { Texture=tex; MinFilter=POINT; MagFilter=POINT; };
TEX(GridNow,ATLAS_W,ATLAS_H) TEX(GridOld,ATLAS_W,ATLAS_H)
NEAREST(GridS,GridNow) NEAREST(OldGridS,GridOld)
TEX(SourceLight,(BUFFER_WIDTH+3)/4,(BUFFER_HEIGHT+3)/4)
sampler2D SourceS { Texture=SourceLight; MinFilter=LINEAR; MagFilter=LINEAR; };
TEX(LightNow,HALF_W,HALF_H) TEX(LightOld,HALF_W,HALF_H)
TEX(GlossNow,HALF_W,HALF_H) TEX(GlossOld,HALF_W,HALF_H)
TEX(GuideNow,HALF_W,HALF_H) TEX(GuideOld,HALF_W,HALF_H)
NEAREST(LightS,LightNow) NEAREST(OldLightS,LightOld)
NEAREST(GlossS,GlossNow) NEAREST(OldGlossS,GlossOld)
NEAREST(GuideS,GuideNow) NEAREST(OldGuideS,GuideOld)

static const int3 GridSize=int3(64,64,32);
static const float Cell=14.0;
static const float2 Pixel=float2(BUFFER_RCP_WIDTH,BUFFER_RCP_HEIGHT);
static const float2 HalfPixel=1.0/float2(HALF_W,HALF_H);
void Triangle(uint id:SV_VertexID,out float4 pos:SV_Position,out float2 uv:TEXCOORD0) {
    uv=float2(id==2?2.:0.,id==1?2.:0.);
    pos=float4(uv*float2(2,-2)+float2(-1,1),0,1);
}
float3 scene(float2 uv) {
    return State.z>.5 ? tex2Dlod(WorldS,float4(uv.x,1.0-uv.y,0,0)).rgb : tex2Dlod(ColorS,float4(uv,0,0)).rgb;
}
float3 toLinear(float3 c) { return pow(saturate(c),2.2); }
float3 encode(float3 c) { return pow(saturate(c),1./2.2); }
#ifndef RESHADE_DEPTH_INPUT_IS_UPSIDE_DOWN
#define RESHADE_DEPTH_INPUT_IS_UPSIDE_DOWN 0
#endif
float hardwareDepth(float2 uv) {
#if RESHADE_DEPTH_INPUT_IS_UPSIDE_DOWN
    uv.y = 1.0 - uv.y;
#endif
    return tex2Dlod(DepthS,float4(uv,0,0)).r;
}
float axial(float2 uv) {
    float d=hardwareDepth(uv);
    return Projection.w/min(2.*d-1.+Projection.z,-.00001);
}
float3 worldPos(float2 uv,float z) {
    float2 ndc=float2(uv.x*2.-1.,1.-2.*uv.y);
    return Eye.xyz+z*(Forward.xyz+Right.xyz*(ndc.x/Projection.x)+Up.xyz*(ndc.y/Projection.y));
}
float3 projectWorld(float3 p,float3 eye,float3 right,float3 up,float3 front,float2 focal) {
    float3 d=p-eye;
    float z=dot(front,d);
    return float3(.5+.5*float2(dot(right,d),-dot(up,d))*focal/max(z,.01),z);
}
float3 projectCurrent(float3 p) {
    return projectWorld(p,Eye.xyz,Right.xyz,Up.xyz,Forward.xyz,Projection.xy);
}
bool onScreen(float3 q) { return q.z>4. && all(q.xy>Pixel) && all(q.xy<1.-Pixel); }
float3 normalAt(float2 uv,float3 p) {
    float2 dx=float2(Pixel.x,0), dy=float2(0,Pixel.y);
    float3 l=p-worldPos(uv-dx,axial(uv-dx)),r=worldPos(uv+dx,axial(uv+dx))-p;
    float3 a=p-worldPos(uv-dy,axial(uv-dy)),b=worldPos(uv+dy,axial(uv+dy))-p;
    float3 n=cross(dot(l,l)<dot(r,r)?l:r,dot(a,a)<dot(b,b)?a:b);
    return dot(n,n)<1.e-9 ? normalize(Eye.xyz-p) : normalize(dot(n,Eye.xyz-p)<0.?-n:n);
}
// Average outgoing light over a small, depth-compatible patch for diffuse rays.
// Keep mirror samples sharp and keep the world cache in the same linear units.
float4 PrefilterSource(float4 sv:SV_Position,float2 uv:TEXCOORD0):SV_Target {
    float center=axial(uv);
    float3 sum=toLinear(scene(uv))*2.;
    float total=2.;
    [unroll] for(int y=-1;y<=1;y++) [unroll] for(int x=-1;x<=1;x++) {
        float2 at=clamp(uv+float2(x,y)*Pixel*3.,Pixel,1.-Pixel);
        float weight=1.-smoothstep(.015,.06,abs(axial(at)-center)/max(center,1.));
        sum+=weight*toLinear(scene(at));
        total+=weight;
    }
    return float4(sum/total,center);
}
float3 sampleHit(float2 uv,float z,bool glossy) {
    float3 sharp=toLinear(scene(uv));
    if(glossy) return sharp;
    float4 broad=tex2Dlod(SourceS,float4(uv,0,0));
    float match=1.-smoothstep(.015,.06,abs(broad.a-z)/max(z,1.));
    return lerp(sharp,broad.rgb,.75*match);
}
int3 gridStart(float3 eye) { return int3(floor(eye/Cell))-int3(32,32,10); }
bool inGrid(int3 c) { return all(c>=0)&&all(c<GridSize); }
float2 gridUV(int3 c) {
    int2 pixel=c.xy+int2(c.z%8,c.z/8)*64;
    return (float2(pixel)+.5)/float2(ATLAS_W,ATLAS_H);
}
float4 UpdateGrid(float4 sv:SV_Position,float2 uv:TEXCOORD0):SV_Target {
    if(State.x<.5) return 0;
    int2 pixel=int2(uv*float2(ATLAS_W,ATLAS_H));
    int3 cell=int3(pixel.x%64,pixel.y%64,(pixel.y/64)*8+pixel.x/64)+gridStart(Eye.xyz);
    int3 oldCell=cell-gridStart(PriorEye.xyz);
    float4 old=0;
    if(State.y>.5 && inGrid(oldCell)) old=tex2Dlod(OldGridS,float4(gridUV(oldCell),0,0));
    old.a=max(0.,old.a-1.);
    float3 center=(float3(cell)+.5)*Cell;
    float3 q=projectCurrent(center);
    if(!onScreen(q)) return old;
    float z=axial(q.xy);
    // Observe a surface within this cell; in known free space erase obsolete occupancy.
    float3 hit=worldPos(q.xy,z);
    if(all(abs(hit-center)<Cell*.62) && z>10.) return float4(toLinear(scene(q.xy)),150.);
    if(z>q.z+Cell*1.15) return 0;
    return old;
}
float4 SaveGrid(float4 sv:SV_Position,float2 uv:TEXCOORD0):SV_Target {
    return tex2Dlod(GridS,float4(uv,0,0));
}
// Both diffuse and glossy misses look up the same cache of observed surfaces.
float4 traceGrid(float3 p,float3 n,float3 dir,out float fromGrid) {
    fromGrid=0.;
    if(Modes.x>.5) return float4(0,0,0,-1);
    int3 start=gridStart(Eye.xyz);
    float3 g=(p+n*(Cell*1.05)+dir*(Cell*.5))/Cell-float3(start);
    int3 idx=int3(floor(g)),stepCell=int3(sign(dir));
    float3 stride=Cell/max(abs(dir),.00001);
    float3 next=float3(dir.x>=0.?1.-frac(g.x):frac(g.x),dir.y>=0.?1.-frac(g.y):frac(g.y),dir.z>=0.?1.-frac(g.z):frac(g.z))*stride;
    float t=Cell;
    [loop] for(int j=0;j<56;j++) {
        if(!inGrid(idx)||t>570.) break;
        float4 voxel=tex2Dlod(GridS,float4(gridUV(idx),0,0));
        if(voxel.a>.5) { fromGrid=1.; return float4(voxel.rgb,t); }
        if(next.x<next.y && next.x<next.z) {t=next.x;next.x+=stride.x;idx.x+=stepCell.x;}
        else if(next.y<next.z) {t=next.y;next.y+=stride.y;idx.y+=stepCell.y;}
        else {t=next.z;next.z+=stride.z;idx.z+=stepCell.z;}
    }
    return float4(0,0,0,-1);
}
// Return linear incident RGB and hit distance. Refine glossy hits so thin lights
// are sampled close to the depth crossing instead of at the next coarse step.
float4 traceScreen(float3 p,float3 n,float3 dir,bool glossy) {
    float3 origin=p+n*(glossy?1.5:3.);
    float previousT=0.,t=4.;
    bool wasInFront=false;
    [loop] for(int i=0;i<36;i++) {
        float3 q=projectCurrent(origin+t*dir);
        if(!onScreen(q)) break;
        float surfaceZ=axial(q.xy);
        float diff=q.z-surfaceZ;
        if(glossy && wasInFront && diff>=0.) {
            float lo=previousT,hi=t;
            [unroll] for(int k=0;k<5;k++) {
                float mid=(lo+hi)*.5;
                float3 probe=projectCurrent(origin+mid*dir);
                if(probe.z>=axial(probe.xy)) hi=mid; else lo=mid;
            }
            float3 hit=projectCurrent(origin+hi*dir);
            float depth=axial(hit.xy);
            if(hit.z-depth<clamp(hi*.025,2.,8.) && dot(worldPos(hit.xy,depth)-p,n)>.8)
                return float4(toLinear(scene(hit.xy)),hi);
        } else if(diff>=0. && diff<clamp(t*.055,3.,13.) && dot(worldPos(q.xy,surfaceZ)-p,n)>.8) {
            return float4(sampleHit(q.xy,surfaceZ,glossy),t);
        }
        previousT=t; wasInFront=diff<0.;
        t+=4.+t*.095;
    }
    return float4(0,0,0,-1);
}
float peakChannel(float3 c) { return max(c.r,max(c.g,c.b)); }
struct LightingOut {float4 light:SV_Target0; float4 gloss:SV_Target1; float4 guide:SV_Target2;};
float random01(float2 v) { return frac(52.9829189*frac(dot(v,float2(.06711056,.00583715)))); }
LightingOut Trace(float4 sv:SV_Position,float2 uv:TEXCOORD0) {
    LightingOut o; o.light=0;o.gloss=0;o.guide=0;
    if(State.x<.5) return o;
    float z=axial(uv);
    if(hardwareDepth(uv)>=.999999 || z<7.) return o;
    float3 p=worldPos(uv,z),n=normalAt(uv,p);
    float3 tang=normalize(cross(n,abs(n.z)<.92?float3(0,0,1):float3(0,1,0))),bitang=cross(n,tang);
    float2 pixel=floor(uv*float2(HALF_W,HALF_H));
    float rot=random01(pixel)+frac(State.w*.618033989);
    float rOff=frac(random01(pixel.yx+41.)+State.w*.32471796);
    const int diffuseSamples = 16;
    float3 radiance=0;
    float occ=0.,proxy=0.;
    [loop] for(int i=0;i<diffuseSamples;i++) {
        float u=(float(i)+rOff)/float(diffuseSamples);
        float a=6.2831853*frac(rot+float(i)*.618033989);
        float3 dir=n*sqrt(1.-u)+(tang*cos(a)+bitang*sin(a))*sqrt(u);
        float fallback=0.;
        float4 h=traceScreen(p,n,dir,false);
        if(h.a<0.) h=traceGrid(p,n,dir,fallback);
        if(h.a>=0.) {
            // Captured light is display-referred; give bright sources a bounded
            // boost while keeping the weak response of ordinary wall textures.
            radiance+=h.rgb*(1.+1.8*smoothstep(.12,.85,peakChannel(h.rgb)));
            occ+=saturate(1.-h.a/85.);
        }
        proxy+=fallback;
    }
    o.light=float4(radiance,occ)/float(diffuseSamples);
    float floorWeight=smoothstep(.78,.96,n.z);
    float3 v=normalize(p-Eye.xyz),refDir=reflect(v,n);
    float cachedShare=0.;
    if(floorWeight>.005) {
        float3 raySide=normalize(cross(refDir,abs(refDir.z)<.95?float3(0,0,1):float3(0,1,0)));
        float phase=6.2831853*random01(pixel);
        float3 offset=.019*(cos(phase)*raySide+sin(phase)*cross(refDir,raySide));
        float3 reflected=0.;
        float missWeight=0.;
        [unroll] for(int ray=-1;ray<=1;ray++) {
            float weight=(ray==0?.5:.25);
            float4 hit=traceScreen(p,n,normalize(refDir+float(ray)*offset),true);
            if(hit.a>=0.) reflected+=hit.rgb*weight;
            else missWeight+=weight;
        }
        float grazing=1.-saturate(dot(-v,n));
        reflected*=.30+.70*grazing*grazing;
        // One lookup suffices for this footprint in the coarse grid. Keep its
        // older sampling pattern and temper the brightness of uncertain hits.
        if(missWeight>0.) {
            float fromGrid;
            float3 gridDir=normalize(refDir+.03*tang*cos(rot*6.28));
            float4 coarse=traceGrid(p,n,gridDir,fromGrid);
            if(coarse.a>=0.) {
                cachedShare=missWeight;
                reflected+=missWeight*coarse.rgb*(.20+.80*grazing*grazing*grazing)*.60;
            }
        }
        o.gloss.rgb=reflected*floorWeight;
    }
    o.gloss.a=proxy/float(diffuseSamples);
    o.guide=float4(n,z);
    float3 q=projectWorld(p,PriorEye.xyz,PriorRight.xyz,PriorUp.xyz,PriorForward.xyz,PriorProj.xy);
    if(State.y>.5 && onScreen(q)) {
        float4 guide=tex2Dlod(OldGuideS,float4(q.xy,0,0));
        if(abs(guide.a-q.z)<max(3.,q.z*.012) && dot(guide.xyz,n)>.92) {
            float4 history=tex2Dlod(OldLightS,float4(q.xy,0,0));
            float4 gloss=tex2Dlod(OldGlossS,float4(q.xy,0,0));
            bool still=all(abs(Eye.xyz-PriorEye.xyz)<.002) &&
                dot(Forward.xyz,PriorForward.xyz)>.9999999 && dot(Up.xyz,PriorUp.xyz)>.9999999 &&
                all(abs(Projection.xy-PriorProj.xy)<.00001);
            // Accumulate more diffuse samples only on stable, matching surfaces.
            // Lighting discontinuities and moving views keep the shorter history.
            float difference=abs(dot(history.rgb-o.light.rgb,float3(.2126,.7152,.0722)));
            float trust=still ? 1.-smoothstep(.16,.40,difference) : 0.;
            o.light=lerp(o.light,clamp(history,o.light-.24,o.light+.24),lerp(.82,.968,trust));
            o.gloss=lerp(o.gloss,clamp(gloss,o.gloss-.22,o.gloss+.22),still?lerp(.88,.81,cachedShare):.72);
        }
    }
    return o;
}
LightingOut SaveLighting(float4 sv:SV_Position,float2 uv:TEXCOORD0) {
    LightingOut o;
    o.light=tex2Dlod(LightS,float4(uv,0,0));o.gloss=tex2Dlod(GlossS,float4(uv,0,0));
    o.guide=tex2Dlod(GuideS,float4(uv,0,0));return o;
}
float4 Composite(float4 sv:SV_Position,float2 uv:TEXCOORD0):SV_Target {
    float4 original=tex2Dlod(ColorS,float4(uv,0,0));
    if(State.x<.5) return original;
    float3 base=scene(uv);
    // Pixels subsequently drawn by the HUD, score screen or weapon keep their game colors.
    if(State.z>.5 && any(abs(base-original.rgb)>.012)) return original;
    float4 guide=tex2Dlod(GuideS,float4(uv,0,0));
    float z=axial(uv);
    if(guide.a<1. || abs(z-guide.a)>max(10.,z*.08)) return original;
    float4 light=0.,gloss=0.; float weights=0.;
    [unroll] for(int y=-2;y<=2;y++) { [unroll] for(int x=-2;x<=2;x++) {
        float2 at=uv+float2(x,y)*HalfPixel;
        float4 g=tex2Dlod(GuideS,float4(at,0,0));
        float w=exp(-abs(g.a-z)/max(2.,z*.014))*pow(saturate(dot(g.xyz,guide.xyz)),8.)/(1.+x*x+y*y);
        light+=w*tex2Dlod(LightS,float4(at,0,0));gloss+=w*tex2Dlod(GlossS,float4(at,0,0));weights+=w;
    }}
    light/=max(weights,.0001);gloss/=max(weights,.0001);
    if(Modes.y>.5 && Modes.y<1.5) return float4(encode(light.rgb*2.),1);
    if(Modes.y>1.5 && Modes.y<2.5) return float4((1.-light.aaa),1);
    if(Modes.y>2.5 && Modes.y<3.5) return float4(encode(gloss.rgb*2.),1);
    if(Modes.y>3.5) return float4(gloss.a,.22*gloss.a,0,1);
    float3 baseLight=toLinear(base);
    float3 receiver=clamp(sqrt(baseLight),.17,.84);
    float3 diffuse=GIAmount*receiver*light.rgb;
    float3 specular=ReflectionAmount*gloss.rgb;
    // Leave contrast in already bright surfaces; preserve the original RGB
    // exactly when all three contributions are disabled.
    float3 headroom=1.-baseLight;
    float3 result=baseLight*(1.-AOAmount*light.a)+headroom*(diffuse+specular);
    return float4(encode(result),original.a);
}
technique ArenaLighting {
    pass IlluminationSource { VertexShader=Triangle; PixelShader=PrefilterSource; RenderTarget=SourceLight; }
    pass Voxelize { VertexShader=Triangle; PixelShader=UpdateGrid; RenderTarget=GridNow; }
    pass KeepGrid { VertexShader=Triangle; PixelShader=SaveGrid; RenderTarget=GridOld; }
    pass Bounce { VertexShader=Triangle; PixelShader=Trace; RenderTarget0=LightNow; RenderTarget1=GlossNow; RenderTarget2=GuideNow; }
    pass History { VertexShader=Triangle; PixelShader=SaveLighting; RenderTarget0=LightOld; RenderTarget1=GlossOld; RenderTarget2=GuideOld; }
    pass Present { VertexShader=Triangle; PixelShader=Composite; }
}
