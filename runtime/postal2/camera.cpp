// Unreal Engine 2 OpenGLDrv camera and opt-in audit readback.
#include "../shared/runtime.hpp"
#include <vector>

namespace f3 {
struct Postal2 : Hooks {
    static constexpr float viewZ = 1.f;
    static constexpr bool monitorDepthClears = true;
    int clears = 0;
    char auditPath[MAX_PATH]{};
    bool lookingDown = false;
    Clock::time_point downSince{};
    // Own the DEPTH semantic for this game. The Generic Depth add-on must be
    // disabled in its ReShade.ini. OpenGL copy coordinates have their origin
    // at the bottom left, so the depth sampler uses the same Y flip as PreHud.
    api::resource depth{};
    api::resource_view depthView{};
    uint32_t width = 0, height = 0;
    GLint depthBits = 0;
    bool depthCopied = false;
    bool reportedMismatch = false;
    FILE *depthLog = nullptr;
    unsigned copies = 0;

    bool bound(api::effect_runtime *rt) const {
        if (!depthView.handle) return false;
        const auto variable = rt->find_texture_variable(effect, "GameDepth");
        api::resource_view srv{};
        if (variable.handle) rt->get_texture_binding(variable, &srv, nullptr);
        return srv.handle == depthView.handle;
    }
    void releaseDepth(api::effect_runtime *rt) {
        if (depthView.handle) {
            rt->update_texture_bindings("DEPTH", {}, {});
            rt->get_device()->destroy_resource_view(depthView);
        }
        if (depth.handle) rt->get_device()->destroy_resource(depth);
        depth = {};
        depthView = {};
        depthCopied = false;
        depthBits = 0;
        width = height = 0;
    }
    void destroyDepth(api::effect_runtime *rt) {
        releaseDepth(rt);
        if (depthLog) fclose(depthLog);
        depthLog = nullptr;
    }
    void setupDepth(api::effect_runtime *rt) {
        releaseDepth(rt);
        reportedMismatch = false;
        // ReShade also notifies at startup before the asynchronous effect
        // compilation has finished. Bind only once its consumer is present.
        if (!rt->find_texture_variable(effect, "GameDepth").handle) {
            if (rt->find_texture_variable(effect, "PreHud").handle)
                reshade::log::message(reshade::log::level::error, "POSTAL 2 F3: GameDepth is missing from the loaded effect.");
            return;
        }
        rt->get_screenshot_width_and_height(&width, &height);
        auto *device = rt->get_device();
        constexpr auto format = api::format::d24_unorm_x8_uint;
        constexpr auto usage = api::resource_usage::shader_resource;
        const api::resource_desc desc(width, height, 1, 1, format, 1,
            api::memory_heap::default_, usage | api::resource_usage::copy_dest);
        if (!width || !height || !device->create_resource(desc, nullptr, usage, &depth) ||
            (depth.handle >> 40) != GL_TEXTURE_2D ||
            !device->create_resource_view(depth, usage, api::resource_view_desc(format), &depthView)) {
            reshade::log::message(reshade::log::level::error, "POSTAL 2 F3: could not allocate the D24 depth snapshot.");
            releaseDepth(rt);
            return;
        }
        GLint oldTexture = 0;
        glGetIntegerv(GL_TEXTURE_BINDING_2D, &oldTexture);
        glBindTexture(GL_TEXTURE_2D, static_cast<GLuint>(depth.handle));
        constexpr GLenum textureDepthSize = 0x884A;
        glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, textureDepthSize, &depthBits);
        glBindTexture(GL_TEXTURE_2D, oldTexture);
        rt->update_texture_bindings("DEPTH", depthView, depthView);
        if (depthBits != 24 || !bound(rt)) {
            reshade::log::message(reshade::log::level::error, "POSTAL 2 F3: expected a 24-bit DEPTH binding on GameDepth.");
            releaseDepth(rt);
            return;
        }
        reshade::log::message(reshade::log::level::info, "POSTAL 2 F3: pre-HUD D24 texture bound to DEPTH.");
    }
    void captureDepth(GLint drawFbo, uint32_t w, uint32_t h) {
        if (!depth.handle) return;
        if (drawFbo != 0 || w != width || h != height) {
            if (!reportedMismatch)
                reshade::log::message(reshade::log::level::error, "POSTAL 2 F3: unexpected framebuffer or depth snapshot dimensions.");
            reportedMismatch = true;
            return;
        }
        glBindTexture(GL_TEXTURE_2D, static_cast<GLuint>(depth.handle));
        // GL uses the texture's internal format to select the depth plane.
        // Do not call glReadBuffer with a depth attachment enumerant.
        glCopyTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, 0, 0, width, height);
        depthCopied = true;
        ++copies;
    }
    bool hasDepth() const { return depthCopied; }
    void logDepth(api::effect_runtime *rt, int frame) {
        if (!depthLog) return;
        const bool attached = bound(rt);
        fprintf(depthLog, "%d,%u,%u,%u,%d,%d,%d,%d,%d\n", frame, width, height, copies,
            depthCopied, attached, depthCopied && attached && depthBits == 24, depthBits, clears);
        if (frame%64 == 0) fflush(depthLog);
    }

    void init() {
        depthLog = openLog("F3_DEPTH_LOG",
            "frame,width,height,copy_index,copied,bound,valid,depth_bits,clears\n");
        const DWORD length = GetEnvironmentVariableA("F3_AUDIT", auditPath, MAX_PATH);
        if (!length || length >= MAX_PATH) auditPath[0] = 0;
    }
    void reload() { lookingDown = false; }
    void onDepthClear() { ++clears; }
    // The first clear precedes the sky, the second precedes the world.
    bool worldPhase() const { return clears >= 2; }
    void advance(bool reusable) {
        depthCopied = false;
        clears = 0;
        if (!reusable) lookingDown = false;
    }

    void saveTexture(api::effect_runtime *rt, const char *name, GLenum type, int frame) const {
        const auto variable = rt->find_texture_variable(effect, name);
        if (!variable.handle) return;
        api::resource_view view{};
        rt->get_texture_binding(variable, &view, nullptr);
        if (!view.handle) return;
        const auto resource = rt->get_device()->get_resource_from_view(view);
        if ((resource.handle >> 40) != GL_TEXTURE_2D) return;
        using BindBuffer = void (APIENTRY *)(GLenum, GLuint);
        static const auto bindBuffer = reinterpret_cast<BindBuffer>(wglGetProcAddress("glBindBuffer"));
        if (!bindBuffer) return;
        GLint buffer, texture, w, h;
        glGetIntegerv(0x88ED, &buffer);
        glGetIntegerv(GL_TEXTURE_BINDING_2D, &texture);
        glPushClientAttrib(GL_CLIENT_PIXEL_STORE_BIT);
        bindBuffer(0x88EB, 0);
        glPixelStorei(GL_PACK_ALIGNMENT, 1);
        glPixelStorei(GL_PACK_ROW_LENGTH, 0);
        glPixelStorei(GL_PACK_SKIP_ROWS, 0);
        glPixelStorei(GL_PACK_SKIP_PIXELS, 0);
        glBindTexture(GL_TEXTURE_2D, static_cast<GLuint>(resource.handle));
        glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_WIDTH, &w);
        glGetTexLevelParameteriv(GL_TEXTURE_2D, 0, GL_TEXTURE_HEIGHT, &h);
        if (w > 0 && w <= 1280 && h > 0 && h <= 720) {
            std::vector<unsigned char> data(std::size_t(w)*h*4*(type == GL_FLOAT ? sizeof(float) : 1));
            glGetTexImage(GL_TEXTURE_2D, 0, GL_RGBA, type, data.data());
            char path[MAX_PATH];
            FILE *file = nullptr;
            if (_snprintf_s(path, sizeof(path), _TRUNCATE, "%s\\%05d-%s.bin", auditPath, frame, name) > 0 &&
                fopen_s(&file, path, "wb") == 0) {
                fwrite(data.data(), 1, data.size(), file);
                fclose(file);
            }
        }
        glBindTexture(GL_TEXTURE_2D, texture);
        glPopClientAttrib();
        bindBuffer(0x88EB, buffer);
    }
    void finish(api::effect_runtime *rt, const Pose &current, int frame, bool applied, Clock::time_point sample) {
        if (!auditPath[0] || !applied) return;
        if (current.forward[2] >= -.40f) { lookingDown = false; return; }
        if (!lookingDown) {
            lookingDown = true;
            downSince = sample;
        }
        const double elapsed = std::chrono::duration<double>(sample - downSince).count();
        if (frame%6 == 0 && (elapsed <= .35 || (elapsed >= 1.30 && elapsed <= 1.55))) {
            saveTexture(rt, "AuditHit", GL_FLOAT, frame);
            saveTexture(rt, "ControlColor", GL_UNSIGNED_BYTE, frame);
        }
    }
};
} // namespace f3

extern "C" __declspec(dllexport) const char *NAME = "POSTAL 2 F3 Camera";
extern "C" __declspec(dllexport) const char *DESCRIPTION = "Supplies POSTAL 2 world-camera transforms and pre-HUD color to ArenaLighting.fx.";
BOOL APIENTRY DllMain(HMODULE h, DWORD reason, LPVOID) {
    return f3::Runtime<f3::Postal2>::entry(h, reason);
}
