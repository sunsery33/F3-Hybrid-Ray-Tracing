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
