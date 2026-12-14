#define F3_TEMPORAL 1
#define F3_SPATIAL 1
#define F3_ADAPTIVE 0
// Shared one-bounce lighting. Each host adapter normalizes its camera and depth.
// The production defaults below are also the D variant in the ablation.
#ifndef F3_TEMPORAL
#define F3_TEMPORAL 1
#endif
#ifndef F3_SPATIAL
#define F3_SPATIAL 1
#endif
#ifndef F3_ADAPTIVE
#define F3_ADAPTIVE 1
#endif
#ifndef F3_WORLD_CACHE
#define F3_WORLD_CACHE 1
#endif
#ifndef F3_PROFILE
#define F3_PROFILE 0
#endif
uniform float4 CacheTime < hidden=true; >; // elapsed seconds, lifetime seconds, reserved, reserved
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
#if F3_WORLD_CACHE
// FP16 countdowns drift or stall at high refresh rates. Store seconds in FP32.
texture2D GridNow { Width=ATLAS_W; Height=ATLAS_H; Format=RGBA32F; };
texture2D GridOld { Width=ATLAS_W; Height=ATLAS_H; Format=RGBA32F; };
NEAREST(GridS,GridNow) NEAREST(OldGridS,GridOld)
// xy = octahedral unit normal, z = signed plane offset in cell units,
// w = support from repeated observations, discounted while the surface is hidden.
TEX(SurfaceNow,ATLAS_W,ATLAS_H) TEX(SurfaceOld,ATLAS_W,ATLAS_H)
NEAREST(SurfaceS,SurfaceNow) NEAREST(OldSurfaceS,SurfaceOld)
#endif
TEX(SourceLight,(BUFFER_WIDTH+3)/4,(BUFFER_HEIGHT+3)/4)
sampler2D SourceS { Texture=SourceLight; MinFilter=LINEAR; MagFilter=LINEAR; };
texture2D Depth4  { Width=(BUFFER_WIDTH+3)/4; Height=(BUFFER_HEIGHT+3)/4; Format=RG16F; };
texture2D Depth16 { Width=(BUFFER_WIDTH+15)/16; Height=(BUFFER_HEIGHT+15)/16; Format=RG16F; };
NEAREST(Depth4S,Depth4) NEAREST(Depth16S,Depth16)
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
// On distant floors, adjacent samples of the game's depth buffer can quantize to the
// same value. Estimate the tangent over a longer span. A plane is linear in reciprocal
// depth, so the outer taps also tell us which side is more likely to cross an edge.
float3 surfaceTangent(float2 uv,float3 p,float z,float2 stepUV) {
    float za=axial(uv-stepUV), zb=axial(uv+stepUV);
    float zaa=axial(uv-2.*stepUV), zbb=axial(uv+2.*stepUV);
    float iz=1./max(z,.01), ia=1./max(za,.01), ib=1./max(zb,.01);
    float errorA=abs(2.*ia-1./max(zaa,.01)-iz);
    float errorB=abs(2.*ib-1./max(zbb,.01)-iz);
    float3 a=worldPos(uv-stepUV,za), b=worldPos(uv+stepUV,zb);
    float tol=max(.00001,iz*.007);
    if(max(errorA,errorB)<tol && abs(ia+ib-2.*iz)<2.*tol)
        return b-a;
    if(abs(ia-iz)>iz*.15) errorA+=iz;
    if(abs(ib-iz)>iz*.15) errorB+=iz;
    return errorA<errorB ? p-a : b-p;
}
float3 normalAt(float2 uv,float3 p) {
    float z=dot(Forward.xyz,p-Eye.xyz);
    float radius=clamp(3.+z/120.,3.,8.);
    float3 dx=surfaceTangent(uv,p,z,float2(Pixel.x*radius,0));
    float3 dy=surfaceTangent(uv,p,z,float2(0,Pixel.y*radius));
    float3 n=cross(dx,dy);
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
float3 sampleHit(float2 uv,float z) {
    float3 sharp=toLinear(scene(uv));
    float4 broad=tex2Dlod(SourceS,float4(uv,0,0));
    float match=1.-smoothstep(.015,.06,abs(broad.a-z)/max(z,1.));
    return lerp(sharp,broad.rgb,.75*match);
}
// Use conservative screen-tile depth bounds so mirror rays do not step over thin lights.
float4 BuildDepth4(float4 sv:SV_Position,float2 uv:TEXCOORD0):SV_Target {
    float2 origin=floor(uv*float2((BUFFER_WIDTH+3)/4,(BUFFER_HEIGHT+3)/4))*4.;
    float2 bounds=float2(64000.,0.);
    [unroll] for(int y=0;y<4;y++) [unroll] for(int x=0;x<4;x++) {
        float2 at=min((origin+float2(x+.5,y+.5))*Pixel,1.-.5*Pixel);
        float z=clamp(axial(at),0.,64000.);
        bounds=float2(min(bounds.x,z),max(bounds.y,z));
    }
    return float4(bounds,0,0);
}
float4 BuildDepth16(float4 sv:SV_Position,float2 uv:TEXCOORD0):SV_Target {
    float2 origin=floor(uv*float2((BUFFER_WIDTH+15)/16,(BUFFER_HEIGHT+15)/16))*4.;
    const float2 texel=1./float2((BUFFER_WIDTH+3)/4,(BUFFER_HEIGHT+3)/4);
    float2 bounds=float2(64000.,0.);
    [unroll] for(int y=0;y<4;y++) [unroll] for(int x=0;x<4;x++) {
        float2 at=min((origin+float2(x+.5,y+.5))*texel,1.-.5*texel);
        float2 z=tex2Dlod(Depth4S,float4(at,0,0)).rg;
        bounds=float2(min(bounds.x,z.x),max(bounds.y,z.y));
    }
    return float4(bounds,0,0);
}
float tileExit(float2 pixel,float2 stepPx,float size) {
    float2 f=frac(pixel/size);
    float2 toEdge=float2(stepPx.x>=0.?1.-f.x:f.x,stepPx.y>=0.?1.-f.y:f.y);
    return min(toEdge.x*size/max(abs(stepPx.x),1.e-7),toEdge.y*size/max(abs(stepPx.y),1.e-7));
}
bool overlapsDepth(float2 bounds,float2 segmentZ) {
    return max(segmentZ.x,segmentZ.y)>=bounds.x-.8 &&
           min(segmentZ.x,segmentZ.y)<=bounds.y+clamp(bounds.y*.012,2.,9.);
}
float3 reflectedSource(float2 uv,float z) {
    float3 sharp=toLinear(scene(uv));
    float4 patch=tex2Dlod(SourceS,float4(uv,0,0));
    float same=1.-smoothstep(.012,.045,abs(z-patch.a)/max(z,1.));
    // Integrate a small footprint on the hit surface, especially at the edge of a lamp.
    float3 energy=lerp(sharp,patch.rgb,.40*same);
    float peak=max(energy.r,max(energy.g,energy.b));
    float highlight=lerp(.50,1.,smoothstep(.035,.28,peak));
    return energy*highlight*(1.+.85*smoothstep(.06,.65,peak));
}
// An almost-horizontal surface can still carry a small angular error from quantized
// depth. Use a level plane only where a wider neighborhood supports that hypothesis.
float3 mirrorNormal(float2 uv,float3 p,float3 n) {
    if(n.z<.987) return n;
    float2 dx=float2(8.*Pixel.x,0),dy=float2(0,8.*Pixel.y);
    float4 heights=float4(worldPos(uv-dx,axial(uv-dx)).z,worldPos(uv+dx,axial(uv+dx)).z,
                          worldPos(uv-dy,axial(uv-dy)).z,worldPos(uv+dy,axial(uv+dy)).z);
    float4 err=abs(heights-p.z);
    float dz=max(max(err.x,err.y),max(err.z,err.w));
    float tolerance=clamp(axial(uv)*.0015,.25,.90);
    float w=smoothstep(.987,.997,n.z)*(1.-smoothstep(tolerance,2.5*tolerance,dz));
    return normalize(lerp(n,float3(0,0,1),w));
}
float4 traceGlossy(float3 p,float3 n,float3 dir) {
    float3 origin=p+n*1.6;
    float3 start=projectCurrent(origin+dir*2.);
    if(!onScreen(start)) return float4(0,0,0,-1);
    float dz=dot(dir,Forward.xyz);
    float lengthWorld=1050.;
    if(dz<-.0001) lengthWorld=min(lengthWorld,(start.z-4.1)/(-dz));
    if(lengthWorld<1.) return float4(0,0,0,-1);
    float3 endPoint=projectCurrent(origin+dir*(2.+lengthWorld));
    float2 startPx=start.xy/Pixel, delta=(endPoint.xy-start.xy)/Pixel;
    float extent=max(abs(delta.x),abs(delta.y));
    if(extent<1.) return float4(0,0,0,-1);
    float2 stepPx=delta/extent;
    float invZ=1./start.z, invSlope=(1./endPoint.z-invZ)/extent;
    float cursor=.65;
    [loop] for(int i=0;i<192 && cursor<extent;i++) {
        float2 px=startPx+stepPx*cursor;
        if(any(px<1.) || any(px>=float2(BUFFER_WIDTH-1,BUFFER_HEIGHT-1))) break;
        float a=1./(invZ+invSlope*cursor);
        float skip=min(tileExit(px,stepPx,16.),extent-cursor);
        float b=1./(invZ+invSlope*(cursor+skip));
        float2 tile=(floor(px/16.)+.5)/float2((BUFFER_WIDTH+15)/16,(BUFFER_HEIGHT+15)/16);
        if(overlapsDepth(tex2Dlod(Depth16S,float4(tile,0,0)).rg,float2(a,b))) {
            skip=min(tileExit(px,stepPx,4.),extent-cursor);
            b=1./(invZ+invSlope*(cursor+skip));
            tile=(floor(px/4.)+.5)/float2((BUFFER_WIDTH+3)/4,(BUFFER_HEIGHT+3)/4);
            if(overlapsDepth(tex2Dlod(Depth4S,float4(tile,0,0)).rg,float2(a,b))) {
                skip=min(tileExit(px,stepPx,1.),extent-cursor);
                b=1./(invZ+invSlope*(cursor+skip));
                float2 at=(floor(px)+.5)*Pixel;
                float z=axial(at);
                if(overlapsDepth(z.xx,float2(a,b)) && hardwareDepth(at)<.999999) {
                    float3 hit=worldPos(at,z);
                    if(dot(hit-p,n)>2. && dot(hit-origin,dir)>3.)
                        return float4(reflectedSource(at,z),distance(hit,p));
                }
            }
        }
        cursor+=skip+.018;
    }
    return float4(0,0,0,-1);
}

#if F3_WORLD_CACHE
int3 gridStart(float3 eye) { return int3(floor(eye/Cell))-int3(32,32,10); }
bool inGrid(int3 c) { return all(c>=0)&&all(c<GridSize); }
float2 gridUV(int3 c) {
    int2 pixel=c.xy+int2(c.z%8,c.z/8)*64;
    return (float2(pixel)+.5)/float2(ATLAS_W,ATLAS_H);
}
float2 encodePlane(float3 n) {
    float2 v=n.xy/max(dot(abs(n),float3(1,1,1)),1.e-6);
    return n.z>=0.?v:(1.-abs(v.yx))*float2(v.x>=0.?1.:-1.,v.y>=0.?1.:-1.);
}
float3 decodePlane(float2 v) {
    float3 n=float3(v,1.-abs(v.x)-abs(v.y));
    float t=saturate(-n.z);
    n.xy-=float2(n.x>=0.?t:-t,n.y>=0.?t:-t);
    return normalize(n);
}
struct CacheRecord { float4 energy:SV_Target0; float4 plane:SV_Target1; };
CacheRecord emptyCell() {
    CacheRecord r; r.energy=0.; r.plane=0.; return r;
}
CacheRecord UpdateGrid(float4 sv:SV_Position,float2 uv:TEXCOORD0) {
    CacheRecord result=emptyCell();
    if(State.x<.5) return result;
    int2 pixel=int2(uv*float2(ATLAS_W,ATLAS_H));
    int3 cell=int3(pixel.x%64,pixel.y%64,(pixel.y/64)*8+pixel.x/64)+gridStart(Eye.xyz);
    int3 oldCell=cell-gridStart(PriorEye.xyz);
    if(State.y>.5 && inGrid(oldCell)) {
        float4 at=float4(gridUV(oldCell),0,0);
        float4 old=tex2Dlod(OldGridS,at);
        if(old.a>CacheTime.x) {
            result.energy=float4(old.rgb,old.a-CacheTime.x);
            result.plane=tex2Dlod(OldSurfaceS,at);
            result.plane.a*=exp2(-CacheTime.x);
        }
    }
    float3 center=(float3(cell)+.5)*Cell;
    float3 q=projectCurrent(center);
    if(!onScreen(q)) return result;
    float z=axial(q.xy);
    // The center ray can intersect an oblique wall several cells away. Recover
    // its tangent plane, then reproject the nearest point and verify its depth.
    if(z>10. && abs(z-q.z)<4.*Cell && hardwareDepth(q.xy)<.999999) {
        float3 samplePoint=worldPos(q.xy,z);
        float3 n=normalAt(q.xy,samplePoint);
        float d=dot(samplePoint-center,n)/Cell;
        float extent=.5*dot(abs(n),float3(1,1,1));
        if(abs(d)<=extent+.025) {
            float3 anchor=center+n*(d*Cell);
            float3 proj=projectCurrent(anchor);
            if(onScreen(proj)) {
                float depth=axial(proj.xy);
                float3 point=worldPos(proj.xy,depth);
                if(depth>10. && hardwareDepth(proj.xy)<.999999 &&
                   abs(depth-proj.z)<max(1.,.14*Cell) && all(abs(point-center)<.56*Cell)) {
                    float offset=dot(point-center,n)/Cell;
                    float3 rgb=toLinear(scene(proj.xy));
                    float confidence=.28;
                    if(result.energy.a>0.) {
                        float3 prior=decodePlane(result.plane.xy);
                        float alignment=dot(prior,n);
                        float delta=abs(result.plane.z-offset);
                        float3 change=abs(result.energy.rgb-rgb);
                        float variation=max(change.r,max(change.g,change.b));
                        float agreement=smoothstep(.78,.97,alignment)*(1.-smoothstep(.05,.24,delta))*
                                        (1.-smoothstep(.09,.40,variation));
                        float support=1.-(1.-result.plane.w)*exp(-14.*CacheTime.x);
                        confidence=lerp(.20,max(.28,support),agreement);
                    }
                    result.energy=float4(rgb,CacheTime.y);
                    result.plane=float4(encodePlane(n),offset,confidence);
                    return result;
                }
            }
        }
    }
    // Only a view of empty space can erase a previously hidden patch.
    if(z>q.z+Cell*1.15) return emptyCell();
    return result;
}
CacheRecord SaveGrid(float4 sv:SV_Position,float2 uv:TEXCOORD0) {
    CacheRecord result;
    result.energy=tex2Dlod(GridS,float4(uv,0,0));
    result.plane=tex2Dlod(SurfaceS,float4(uv,0,0));
    return result;
}
// Both diffuse and glossy misses look up the same cache of observed surfaces.
float4 traceGrid(float3 p,float3 n,float3 dir,out float fromGrid) {
    fromGrid=0.;
    if(Modes.x>.5) return float4(0,0,0,-1);
    int3 start=gridStart(Eye.xyz);
    float3 origin=p+n*.12;
    float3 g=origin/Cell-float3(start);
    int3 idx=int3(floor(g)),stepCell=int3(sign(dir));
    float3 stride=Cell/max(abs(dir),.00001);
    float3 next=float3(dir.x>=0.?1.-frac(g.x):frac(g.x),dir.y>=0.?1.-frac(g.y):frac(g.y),dir.z>=0.?1.-frac(g.z):frac(g.z))*stride;
    float t=0.;
    [loop] for(int j=0;j<56;j++) {
        if(!inGrid(idx)||t>570.) break;
        float4 at=float4(gridUV(idx),0,0);
        float4 voxel=tex2Dlod(GridS,at);
        if(voxel.a>0.) {
            float4 patch=tex2Dlod(SurfaceS,at);
            float3 N=decodePlane(patch.xy);
            float denom=dot(N,dir);
            float exitDistance=min(next.x,min(next.y,next.z));
            // Accept only the part of the plane inside the current DDA segment.
            // Planes face the observing camera. Ignore back faces and self hits.
            if(denom<-.015 && patch.w>.04) {
                float3 center=(float3(idx+start)+.5)*Cell;
                float distanceAlong=(dot(center-origin,N)+patch.z*Cell)/denom;
                // A fixed error along the plane normal grows along a grazing
                // ray. Bound the overlap so adjacent cells cannot leave cracks.
                float tolerance=min(.50,.12/max(-denom,.15));
                if(distanceAlong>1.25 && distanceAlong>=t-tolerance && distanceAlong<=exitDistance+tolerance) {
                    fromGrid=1.;
                    float reliability=smoothstep(.04,.45,patch.w);
                    return float4(voxel.rgb*reliability,distanceAlong);
                }
            }
        }
        if(next.x<next.y && next.x<next.z) {t=next.x;next.x+=stride.x;idx.x+=stepCell.x;}
        else if(next.y<next.z) {t=next.y;next.y+=stride.y;idx.y+=stepCell.y;}
        else {t=next.z;next.z+=stride.z;idx.z+=stepCell.z;}
    }
    return float4(0,0,0,-1);
}
#endif
// Diffuse rays tolerate coarser depth steps than thin specular reflections.
float4 traceDiffuse(float3 p,float3 n,float3 dir) {
    float3 origin=p+n*3.;
    float t=4.;
    [loop] for(int i=0;i<36;i++) {
        float3 q=projectCurrent(origin+t*dir);
        if(!onScreen(q)) break;
        float surfaceZ=axial(q.xy);
        float diff=q.z-surfaceZ;
        if(diff>=0. && diff<clamp(t*.055,3.,13.) && dot(worldPos(q.xy,surfaceZ)-p,n)>.8)
            return float4(sampleHit(q.xy,surfaceZ),t);
        t+=4.+t*.095;
    }
    return float4(0,0,0,-1);
}
float peakChannel(float3 c) { return max(c.r,max(c.g,c.b)); }
// Sparse quadrature of bright, observed surfaces for a single local diffuse bounce.
// Positions, visibility and receiving normals are measured in this game's coordinates.
#define LAMP_COLS 12
#define LAMP_ROWS 8
TEX(LampPatches,LAMP_COLS*4,LAMP_ROWS*4)
TEX(LampPositions,LAMP_COLS,LAMP_ROWS)
TEX(LampRadiances,LAMP_COLS,LAMP_ROWS)
TEX(LampIrradiance,(BUFFER_WIDTH+3)/4,(BUFFER_HEIGHT+3)/4)
NEAREST(LampPatchS,LampPatches)
NEAREST(LampPosS,LampPositions)
NEAREST(LampRadS,LampRadiances)
sampler2D LampIrrS { Texture=LampIrradiance; MinFilter=LINEAR; MagFilter=LINEAR; };

float4 FindLampPatch(float4 sv:SV_Position,float2 uv:TEXCOORD0):SV_Target {
    if (State.x<.5) return 0;
    float2 origin=floor(uv*float2(LAMP_COLS*4,LAMP_ROWS*4));
    float4 peak=0;
    float support=0;
    [unroll] for (int j=0;j<4;j++) [unroll] for (int i=0;i<4;i++) {
        float2 at=(origin+(float2(i,j)+.5)/4.)/float2(LAMP_COLS*4,LAMP_ROWS*4);
        float3 rgb=toLinear(scene(at));
        float energy=max(rgb.r,max(rgb.g,rgb.b));
        float z=axial(at);
        float weight=smoothstep(.08,.36,energy);
        if (z<10. || z>3200. || hardwareDepth(at)>=.999999) weight=0.;
        support+=weight;
        if (weight>0. && energy>peak.w) peak=float4(at,z,energy);
    }
    // Integrate support rather than treating a single bright texel as a full tile.
    peak.w=support/16.;
    return peak;
}

float packLampNormal(float3 n) {
    n/=abs(n.x)+abs(n.y)+abs(n.z);
    float2 oct=n.xy;
    if(n.z<0.) oct=(1.-abs(oct.yx))*float2(oct.x>=0.?1.:-1.,oct.y>=0.?1.:-1.);
    float2 code=floor(saturate(oct*.5+.5)*31.+.5);
    return code.x+32.*code.y;
}
float3 unpackLampNormal(float v) {
    float2 o=float2(v-32.*floor(v/32.),floor(v/32.))*(2./31.)-1.;
    float3 n=float3(o,1.-abs(o.x)-abs(o.y));
    if(n.z<0.) n.xy=(1.-abs(n.yx))*float2(n.x>=0.?1.:-1.,n.y>=0.?1.:-1.);
    return normalize(n);
}
struct LampTile { float4 pos:SV_Target0; float4 rad:SV_Target1; };
LampTile BuildLampTile(float4 sv:SV_Position,float2 uv:TEXCOORD0) {
    LampTile tile; tile.pos=0; tile.rad=0;
    float2 origin=4.*floor(uv*float2(LAMP_COLS,LAMP_ROWS));
    float4 best=0;
    [unroll] for(int j=0;j<4;j++) [unroll] for(int i=0;i<4;i++) {
        float2 at=(origin+float2(i,j)+.5)/float2(LAMP_COLS*4,LAMP_ROWS*4);
        float4 patch=tex2Dlod(LampPatchS,float4(at,0,0));
        if(patch.w>best.w) best=patch;
    }
    if(best.w<=0.) return tile;
    float coverage=0.;
    [unroll] for(int y=0;y<4;y++) [unroll] for(int x=0;x<4;x++) {
        float2 at=(origin+float2(x,y)+.5)/float2(LAMP_COLS*4,LAMP_ROWS*4);
        float4 patch=tex2Dlod(LampPatchS,float4(at,0,0));
        coverage+=patch.w*(1.-smoothstep(.035,.13,abs(patch.z-best.z)/best.z));
    }
    coverage/=16.;
    float3 p=worldPos(best.xy,best.z);
    float3 normal=normalAt(best.xy,p);
    float facing=max(.35,dot(normal,normalize(Eye.xyz-p)));
    float area=4.*best.z*best.z*coverage/(LAMP_COLS*LAMP_ROWS*Projection.x*Projection.y*facing);
    tile.pos=float4(p-Eye.xyz,min(area,6000.));
    tile.rad=float4(toLinear(scene(best.xy)),packLampNormal(normal));
    return tile;
}
bool seesLamp(float3 receiver,float3 source) {
    [unroll] for(int i=1;i<=5;i++) {
        float3 q=projectCurrent(lerp(receiver,source,float(i)/6.));
        if (!onScreen(q) || q.z-axial(q.xy)>max(3.,q.z*.012)) return false;
    }
    return true;
}
float4 GatherLampBounce(float4 sv:SV_Position,float2 uv:TEXCOORD0):SV_Target {
    float z=axial(uv);
    if(State.x<.5 || z<7. || hardwareDepth(uv)>=.999999) return 0;
    float3 p=worldPos(uv,z),n=normalAt(uv,p);
    float3 local=p-Eye.xyz;
    float3 total=0.;
    [loop] for(int k=0;k<LAMP_COLS*LAMP_ROWS;k++) {
        float2 at=(float2(k%LAMP_COLS,k/LAMP_COLS)+.5)/float2(LAMP_COLS,LAMP_ROWS);
        float4 source=tex2Dlod(LampPosS,float4(at,0,0));
        if(source.w<=0.) continue;
        float3 delta=source.xyz-local;
        float dist2=dot(delta,delta);
        if(dist2<9. || dist2>430.*430.) continue;
        float3 wi=delta*rsqrt(dist2);
        float receiverCos=dot(n,wi);
        if(receiverCos<.035) continue;
        float4 light=tex2Dlod(LampRadS,float4(at,0,0));
        float3 sourceNormal=unpackLampNormal(light.w);
        float emitterCos=dot(sourceNormal,-wi);
        float weight=receiverCos*saturate(emitterCos)*source.w/(dist2+source.w+49.);
        weight*=1.-smoothstep(160.*160.,430.*430.,dist2);
        if(weight<.0006) continue;
        if(seesLamp(p+n*2.,Eye.xyz+source.xyz+sourceNormal*2.))
            total+=light.rgb*weight;
    }
    // Bounded artistic gain for bright patches in the captured display-referred game image.
    return float4(total*(2.4/(1.+5.*max(total.r,max(total.g,total.b)))),z);
}
float3 readLampBounce(float2 uv,float z) {
    float4 lamp=tex2Dlod(LampIrrS,float4(uv,0,0));
    return lamp.rgb*(1.-smoothstep(.015,.065,abs(lamp.a-z)/max(z,1.)));
}

// The inputs are display-referred and already contain baked lighting.
// Treat color and texture cues as soft priors, never as material labels.
// x = specular throughput, y = additional roughness. Both unitless.
float2 materialResponse(float2 uv,float z,float3 n) {
    float3 sum=0.;
    float second=0., weight=0.;
    const float3 luma=float3(.2126,.7152,.0722);
    float radius=clamp(6.-z*.006,2.,5.);
    [unroll] for(int j=-1;j<=1;j++) [unroll] for(int i=-1;i<=1;i++) {
        float2 at=clamp(uv+float2(i,j)*Pixel*radius,Pixel,1.-Pixel);
        float dz=abs(axial(at)-z)/max(z,1.);
        float w=(1.-smoothstep(.035,.11,dz))/(1.+.5*(i*i+j*j));
        float3 c=scene(at);
        float y=dot(c,luma);
        sum+=c*w;
        second+=y*y*w;
        weight+=w;
    }
    float3 c=sum/max(weight,.001);
    float y=dot(c,luma);
    float contrast=sqrt(max(0.,second/max(weight,.001)-y*y))/(y+.07);
    float grain=smoothstep(.06,.25,contrast);
    // Warm earth and foliage cues weaken in shadow where hue is unreliable.
    float inv=1./(y+.055);
    float earth=smoothstep(.15,.48,(c.r-c.b)*inv)*smoothstep(.025,.16,(c.g-c.b)*inv);
    float foliage=smoothstep(.025,.20,(c.g-c.r)*inv)*smoothstep(.03,.21,(c.g-c.b)*inv);
    float colored=max(earth,foliage)*lerp(.42,1.,smoothstep(.075,.265,y));
    float slope=1.-smoothstep(.65,.99,n.z);
    float rough=saturate(colored*(.83+.17*grain)+.19*grain+.14*slope);
    // Broader lobes contribute less energy to the sampled mirror direction.
    return float2(1./(1.+8.*rough*rough),rough);
}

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
        float4 h=traceDiffuse(p,n,dir);
#if F3_WORLD_CACHE
        if(h.a<0.) h=traceGrid(p,n,dir,fallback);
#endif
        if(h.a>=0.) {
            // Captured light is display-referred; give bright sources a bounded
            // boost while keeping the weak response of ordinary wall textures.
            radiance+=h.rgb*(1.+1.8*smoothstep(.12,.85,peakChannel(h.rgb)));
            occ+=saturate(1.-h.a/85.);
        }
        proxy+=fallback;
    }
    o.light=float4(radiance,occ)/float(diffuseSamples);
    o.light.rgb+=readLampBounce(uv,z);
    float floorWeight=smoothstep(.60,.94,n.z);
    float3 v=normalize(p-Eye.xyz);
    float cachedShare=0.;
    if(floorWeight>.005) {
        float2 material=materialResponse(uv,z,n);
        floorWeight*=material.x;
        float3 specN=mirrorNormal(uv,p,n);
        float3 screenDir=reflect(v,specN);
        float3 raySide=normalize(cross(screenDir,abs(screenDir.z)<.95?float3(0,0,1):float3(0,1,0)));
        float phase=6.2831853*frac(random01(pixel)+float(int(State.w)%8)*.375);
        float3 offset=(.015+.035*material.y)*(cos(phase)*raySide+sin(phase)*cross(screenDir,raySide));
        float3 reflected=0.;
        float missWeight=0.;
        [unroll] for(int ray=-1;ray<=1;ray++) {
            float weight=(ray==0?.5:.25);
            float4 hit=traceGlossy(p,specN,normalize(screenDir+float(ray)*offset));
            if(hit.a>=0.) reflected+=hit.rgb*weight;
            else missWeight+=weight;
        }
        float grazing=1.-saturate(dot(-v,n));
        reflected*=.49+.68*grazing*grazing;
        // Use the same fitted receiver normal as on-screen reflections.
#if F3_WORLD_CACHE
        if(missWeight>0.) {
            float fromGrid;
            float3 gridDir=normalize(screenDir+(.002+.03*material.y)*tang*cos(rot*6.28));
            float4 coarse=traceGrid(p,specN,gridDir,fromGrid);
            if(coarse.a>=0.) {
                cachedShare=missWeight;
                reflected+=missWeight*coarse.rgb*(.20+.80*grazing*grazing*grazing)*.60;
            }
        }
#endif
        o.gloss.rgb=reflected*floorWeight;
        if(Forward.z<-0.008) o.gloss.rgb=0.;
    }
    o.gloss.a=proxy/float(diffuseSamples);
    o.guide=float4(n,z);
#if F3_TEMPORAL
    float3 q=projectWorld(p,PriorEye.xyz,PriorRight.xyz,PriorUp.xyz,PriorForward.xyz,PriorProj.xy);
    if(State.y>.5 && onScreen(q)) {
        float4 guide=tex2Dlod(OldGuideS,float4(q.xy,0,0));
        if(abs(guide.a-q.z)<max(3.,q.z*.012) && dot(guide.xyz,n)>.92) {
            float4 history=tex2Dlod(OldLightS,float4(q.xy,0,0));
            float4 gloss=tex2Dlod(OldGlossS,float4(q.xy,0,0));
            bool still=all(abs(Eye.xyz-PriorEye.xyz)<.002) &&
                dot(Forward.xyz,PriorForward.xyz)>.9999999 && dot(Up.xyz,PriorUp.xyz)>.9999999 &&
                all(abs(Projection.xy-PriorProj.xy)<.00001);
#if !F3_ADAPTIVE
            // B and C retain the same geometric rejection, luminance gate and
            // neighborhood clamp as D. Only the motion-dependent weight changes.
            still=true;
#endif
            // Accumulate more diffuse samples only on stable, matching surfaces.
            // Lighting discontinuities and moving views keep the shorter history.
            float difference=abs(dot(history.rgb-o.light.rgb,float3(.2126,.7152,.0722)));
            float trust=still ? 1.-smoothstep(.16,.40,difference) : 0.;
            o.light=lerp(o.light,clamp(history,o.light-.24,o.light+.24),lerp(.82,.968,trust));
            o.gloss=lerp(o.gloss,clamp(gloss,o.gloss-.22,o.gloss+.22),still?lerp(.88,.81,cachedShare):.72);
        }
    }
#endif
    return o;
}
LightingOut SaveLighting(float4 sv:SV_Position,float2 uv:TEXCOORD0) {
    LightingOut o;
    o.light=tex2Dlod(LightS,float4(uv,0,0));o.gloss=tex2Dlod(GlossS,float4(uv,0,0));
    o.guide=tex2Dlod(GuideS,float4(uv,0,0));return o;
}
// Apply after history and spatial filtering, to the measured incoming diffuse only.
// Legacy display RGB has already been lit and tone-mapped. Give weak samples
// additional exposure with a bounded shoulder. Zero input produces zero light.
float3 exposeCapturedDiffuse(float3 irradiance) {
    float level=max(irradiance.r,max(irradiance.g,irradiance.b));
    float gain=1.+5.8/(1.+86.*level);
    return gain*irradiance;
}

float4 Composite(float4 sv:SV_Position,float2 uv:TEXCOORD0):SV_Target {
    float pairIndex=floor(sv.x*.5);
    bool baseline=floor(sv.x)>2.*pairIndex;
    uv.x=(2.*pairIndex+.5)*Pixel.x;
    float4 original=tex2Dlod(ColorS,float4(uv,0,0));
    if(State.x<.5) return original;
    float3 base=scene(uv);
    // Pixels subsequently drawn by the HUD, score screen or weapon keep their game colors.
    if(State.z>.5 && any(abs(base-original.rgb)>.012)) return original;
    float4 guide=tex2Dlod(GuideS,float4(uv,0,0));
    float z=axial(uv);
    if(guide.a<1. || abs(z-guide.a)>max(10.,z*.08)) return original;
#if F3_SPATIAL
    float4 light=0.,gloss=0.; float weights=0.;
    [unroll] for(int y=-2;y<=2;y++) { [unroll] for(int x=-2;x<=2;x++) {
        float2 at=uv+float2(x,y)*HalfPixel;
        float4 g=tex2Dlod(GuideS,float4(at,0,0));
        float w=exp(-abs(g.a-z)/max(2.,z*.014))*pow(saturate(dot(g.xyz,guide.xyz)),8.)/(1.+x*x+y*y);
        light+=w*tex2Dlod(LightS,float4(at,0,0));gloss+=w*tex2Dlod(GlossS,float4(at,0,0));weights+=w;
    }}
    light/=max(weights,.0001);gloss/=max(weights,.0001);
#else
    float4 light=tex2Dlod(LightS,float4(uv,0,0));
    float4 gloss=tex2Dlod(GlossS,float4(uv,0,0));
#endif
    if(Modes.y>.5 && Modes.y<1.5) return float4(encode(light.rgb*2.),1);
    if(Modes.y>1.5 && Modes.y<2.5) return float4((1.-light.aaa),1);
    if(Modes.y>2.5 && Modes.y<3.5) return float4(encode(gloss.rgb*2.),1);
    if(Modes.y>3.5) return float4(gloss.a,.22*gloss.a,0,1);
    float3 baseLight=toLinear(base);
    float3 receiver=clamp(sqrt(baseLight),.17,.84);
    float3 diffuse=GIAmount*receiver*exposeCapturedDiffuse(light.rgb);
    float3 specular=ReflectionAmount*gloss.rgb;
    if(baseline) specular=0.;
    // Leave contrast in already bright surfaces; preserve the original RGB
    // exactly when all three contributions are disabled.
    float3 headroom=1.-baseLight;
    float3 result=baseLight*(1.-AOAmount*light.a)+headroom*(diffuse+specular);
    return float4(encode(result),original.a);
}
#if F3_PROFILE
technique F3Prepare {
#else
technique ArenaLighting {
#endif
    pass IlluminationSource { VertexShader=Triangle; PixelShader=PrefilterSource; RenderTarget=SourceLight; }
    pass ReflectionDepth4 { VertexShader=Triangle; PixelShader=BuildDepth4; RenderTarget=Depth4; }
    pass ReflectionDepth16 { VertexShader=Triangle; PixelShader=BuildDepth16; RenderTarget=Depth16; }
    pass SourcePatches { VertexShader=Triangle; PixelShader=FindLampPatch; RenderTarget=LampPatches; }
    pass SourceTiles { VertexShader=Triangle; PixelShader=BuildLampTile; RenderTarget0=LampPositions; RenderTarget1=LampRadiances; }
    pass SourceGather { VertexShader=Triangle; PixelShader=GatherLampBounce; RenderTarget=LampIrradiance; }
#if F3_PROFILE
}
technique F3Grid {
#endif
#if F3_WORLD_CACHE
    pass Voxelize { VertexShader=Triangle; PixelShader=UpdateGrid; RenderTarget0=GridNow; RenderTarget1=SurfaceNow; }
    pass KeepGrid { VertexShader=Triangle; PixelShader=SaveGrid; RenderTarget0=GridOld; RenderTarget1=SurfaceOld; }
#endif
#if F3_PROFILE
}
technique F3Trace {
#endif
    pass Bounce { VertexShader=Triangle; PixelShader=Trace; RenderTarget0=LightNow; RenderTarget1=GlossNow; RenderTarget2=GuideNow; }
#if F3_PROFILE
}
technique ArenaLighting {
#endif
#if F3_TEMPORAL
    pass History { VertexShader=Triangle; PixelShader=SaveLighting; RenderTarget0=LightOld; RenderTarget1=GlossOld; RenderTarget2=GuideOld; }
#endif
    pass Present { VertexShader=Triangle; PixelShader=Composite; }
}
