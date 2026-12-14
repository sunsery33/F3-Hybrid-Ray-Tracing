// id Tech 3 fixed-function camera and the OpenArena DH comparison preset.
#include "../shared/runtime.hpp"

namespace f3 {
struct OpenArena : Hooks {
    static constexpr float viewZ = -1.f;
    unsigned stationaryFrames = 0;
    bool priorDH = false, activeDH = false;

    void reload() {
        stationaryFrames = 0;
        priorDH = activeDH = false;
    }
    void begin(api::effect_runtime *rt, const Pose &current, const Pose &previous, bool valid) {
        const auto denoise = rt->find_technique("dh_uber_rt.fx", "OAStaticDenoise");
        activeDH = valid && rt->get_effects_state() && denoise.handle && rt->get_technique_state(denoise);
        const std::array<float, 2> identity = {1.f, 1.f};
        auto ratio = identity;
        if (activeDH && priorDH)
            ratio = {previous.proj[0] / current.proj[0], previous.proj[1] / current.proj[1]};
        const bool fixedView = activeDH && priorDH && sameView(current, previous) &&
            std::abs(ratio[0]-1.f) < .03f && std::abs(ratio[1]-1.f) < .03f;
        stationaryFrames = fixedView ? std::min(stationaryFrames + 1, 16u) : 0u;
        const auto weight = rt->find_uniform_variable("dh_uber_rt.fx", "StableCameraWeight");
        if (weight.handle) rt->set_uniform_value_float(weight, float(stationaryFrames) / 16.f);
        const auto lens = rt->find_uniform_variable("dh_uber_rt.fx", "PriorFocalRatio");
        if (lens.handle) rt->set_uniform_value_float(lens, fixedView ? ratio.data() : identity.data(), 2);
    }
    void advance(bool) {
        priorDH = activeDH;
        if (!activeDH) stationaryFrames = 0;
        activeDH = false;
    }
};
} // namespace f3

extern "C" __declspec(dllexport) const char *NAME = "OpenArena Lighting Camera";
extern "C" __declspec(dllexport) const char *DESCRIPTION = "Supplies OpenArena world-camera transforms and pre-HUD color to ArenaLighting.fx.";
BOOL APIENTRY DllMain(HMODULE h, DWORD reason, LPVOID) {
    return f3::Runtime<f3::OpenArena>::entry(h, reason);
}
