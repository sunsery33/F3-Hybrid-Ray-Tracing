"""Derive a private per-frame sampler from the project's calibrated OA readback."""
from pathlib import Path


def source():
    base = Path(__file__).resolve().parents[3] / "openarena_offscreen_test/capture.cpp"
    text = base.read_text(encoding="utf8")
    changes = [
        ("frame>=18 && frame%6==0", "frame>=18"),
        # Raw still uses top-left samples of 2x2 blocks. The QA shader puts
        # matched lit / no-specular samples side by side in the output.
        ("const uint32_t W=w/2,H=h/2;", "const uint32_t stride=(stage[0]=='l'?1:2),W=w/stride,H=h/2;"),
        ("static std::vector<unsigned char> half(W*H*3);", "static std::vector<unsigned char> half; half.resize(W*H*3);"),
        ("(h-1-y*2)*w+x*2", "(h-1-y*2)*w+x*stride"),
        ("OpenArena comparison capture", "F3 paired ablation capture"),
    ]
    for old, new in changes:
        if text.count(old) != 1:
            raise RuntimeError(f"Unexpected sampler implementation: {old}")
        text = text.replace(old,new)
    return text


if __name__ == "__main__":
    (Path(__file__).resolve().parent / "build/paired.cpp").write_text(source(),encoding="utf8")
