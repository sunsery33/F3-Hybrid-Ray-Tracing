#pragma once

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstddef>

namespace f3 {
using Vec4 = std::array<float, 4>;
using Clock = std::chrono::steady_clock;
constexpr float cacheLifetimeSeconds = 1.2f;

struct Pose {
    Vec4 eye{}, right{}, up{}, forward{}, proj{};
};

// Each adapter selects the sign of view Z in clip.w. The shader always takes
// positive forward distances and reconstructs them as P14 / (ndcZ + proj.z).
inline bool decodePose(const float *projection, const float *m, float viewZ, Pose &pose) {
    float error = 0.f;
    for (int j = 0; j < 3; ++j) {
        pose.right[j] = m[4*j];
        pose.up[j] = m[4*j+1];
        pose.forward[j] = viewZ * m[4*j+2];
        pose.eye[j] = -(m[4*j]*m[12] + m[4*j+1]*m[13] + m[4*j+2]*m[14]);
        for (int k = 0; k <= j; ++k) {
            const float dot = m[4*j]*m[4*k] + m[4*j+1]*m[4*k+1] + m[4*j+2]*m[4*k+2];
            error += std::abs(dot - float(k == j));
        }
    }
    pose.proj = {projection[0], projection[5], -viewZ * projection[10], projection[14]};
    return error <= .025f;
}

inline bool sameView(const Pose &a, const Pose &b) {
    return a.eye == b.eye && a.forward == b.forward && a.up == b.up;
}

// Static world draws repeatedly submit the same transform. Entity transforms
// get separate votes. A tie goes to the earliest candidate, as in the P0 adapters.
class CameraVotes {
    struct Vote { Pose pose; int draws; };
    std::array<Vote, 48> votes{};
    std::size_t count = 0;
    int total = 0;
public:
    void clear() { count = 0; total = 0; }
    int draws() const { return total; }
    void submit(const Pose &pose) {
        ++total;
        for (std::size_t i = 0; i < count; ++i) {
            if (sameView(votes[i].pose, pose)) {
                ++votes[i].draws;
                return;
            }
        }
        if (count < votes.size()) votes[count++] = {pose, 1};
    }
    int select(Pose &out) const {
        if (!count) { out = {}; return 0; }
        const auto winner = std::max_element(votes.begin(), votes.begin()+count,
            [](const Vote &a, const Vote &b) { return a.draws < b.draws; });
        out = winner->pose;
        return winner->draws;
    }
};

// Measure between the two points where the F3 pass consumes the camera.
// A slow frame must age the cache by the entire interval, even beyond its TTL.
struct History {
    Pose previous{};
    Clock::time_point lastSample{};
    bool reusable = false;
    bool valid = false;
    float seconds = 0.f;

    void update(const Pose &current, bool applied, Clock::time_point now) {
        float distance2 = 0.f;
        for (int i = 0; i < 3; ++i) {
            const float d = current.eye[i] - previous.eye[i];
            distance2 += d*d;
        }
        valid = applied && reusable && distance2 < 160.f*160.f;
        seconds = valid ? std::chrono::duration<float>(now - lastSample).count() : 0.f;
        if (applied) lastSample = now;
    }
    void advance(bool applied, bool switched) {
        reusable = applied && !switched;
        valid = false;
        seconds = 0.f;
    }
};
} // namespace f3
