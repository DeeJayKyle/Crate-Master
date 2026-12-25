#!/usr/bin/env python3
"""Make the listening models CrateMate ships: python packaging/export_onnx.py [OUT_DIR]

Downloads the original weights, checks them, converts them to ONNX (packaging/models
without OUT_DIR) and compares every converted model with the original. Then it makes the
*.int8.onnx copies that are quicker on a processor; one that is too far off is not kept.
Needs packaging/requirements-models.txt; the app itself needs only onnxruntime.

  htdemucs                      MIT      github.com/adefossez/demucs
  Beat This! (small0)           MIT      github.com/CPJKU/beat_this
  All-In-One (harmonix-fold0)   MIT      github.com/mir-aidj/all-in-one
"""

import argparse
import hashlib
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCES = {
    "htdemucs": ("https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th",
                 "8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4"),
    "beat_this": ("https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/small0.ckpt",
                  "6074be2c4d490c5f6101fcc374a1ec72ae93456e23bb6019783b849f5dc7d47b"),
    "allin1": ("https://huggingface.co/taejunkim/allinone/resolve/main/harmonix-fold0-0vra4ys2.pth",
               "0db596dfb0995f41d62f6267d76a9d54c046f1649bd35e1dbeca0c5f9a7b8acd"),
}


def fetch(name: str, folder: Path) -> Path:
    url, digest = SOURCES[name]
    path = folder / f"{name}.weights"
    if not path.is_file():
        print(f"Downloading {name}")
        tmp = path.with_suffix(".part")
        req = urllib.request.Request(url, headers={"User-Agent": "CrateMate-build"})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        tmp.replace(path)
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        path.unlink()
        sys.exit(f"{name}: the download is not the expected file")
    return path


def export(model, inputs, path: Path, names, outputs, shapes=None, limit=1e-3) -> None:
    import numpy as np
    import onnxruntime as ort
    import torch
    model.eval()
    with torch.no_grad():
        want = [w.numpy().copy() for w in model(*inputs)]
        torch.onnx.export(model, inputs, str(path), input_names=names, output_names=outputs,
                          opset_version=18, dynamo=True, external_data=False,
                          dynamic_shapes=shapes, verbose=False)
    got = ort.InferenceSession(str(path)).run(None, {n: x.numpy() for n, x in zip(names, inputs)})
    diff = max(float(np.abs(a - b).max()) for a, b in zip(got, want))
    print(f"{path.name}: {path.stat().st_size / 1e6:.1f} MB, largest difference {diff:.1e}", flush=True)
    if diff > limit:
        sys.exit(f"{path.name} doesn't match the original model")


def stems(weights: Path, out: Path) -> None:
    import torch
    from demucs_infer.states import load_model
    model = load_model(torch.load(weights, map_location="cpu", weights_only=False)).eval()
    n = int(model.segment * model.samplerate)
    mix = torch.randn(1, 2, n) * 0.1
    mag = model._magnitude(model._spec(mix))

    class Core(torch.nn.Module):
        """htdemucs without its Fourier transforms, which graphics cards can't
        run; cratemate/neural.py does them."""

        def __init__(self):
            super().__init__()
            self.m = model
            model._spec = lambda x: self.mag
            model._magnitude = lambda z: z
            model._mask = lambda z, x: x
            model._ispec = self.keep

        def keep(self, x, *_):
            self.spec = x
            return torch.zeros(())

        def forward(self, mix, mag):
            self.mag = mag
            wave = self.m(mix)
            return self.spec, wave

    export(Core(), (mix, mag), out / "htdemucs.onnx", ["mix", "mag"], ["spec", "wave"])
    small(out / "htdemucs.onnx", {"mix": mix.numpy(), "mag": mag.numpy()}, 0.05)


def beats(weights: Path, out: Path) -> None:
    """The small one: on real songs it finds the bars of the large one, in a fraction of the time.
    Pieces of ten seconds, because the work for each grows with the square of its length."""
    import numpy as np
    import torch
    from beat_this.inference import load_model

    class Beats(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.m = load_model(str(weights), "cpu")

        def forward(self, x):
            o = self.m(x)
            return o["beat"], o["downbeat"]

    export(Beats(), (torch.randn(1, 500, 128),), out / "beat_this.onnx", ["spec"],
           ["beat", "downbeat"])
    small(out / "beat_this.onnx", {"spec": np.random.default_rng(1).random((1, 500, 128), np.float32) * 3}, 0.05)


def small(path: Path, feeds: dict, limit: float) -> bool:
    """For processors: a copy with its weights as 8-bit numbers. Kept only when what it gives
    is close to the original's (mean difference below ``limit`` of the mean value)."""
    import numpy as np
    import onnxruntime as ort
    from onnxruntime.quantization import QuantType, quantize_dynamic
    copy = path.with_suffix(".int8.onnx")
    quantize_dynamic(str(path), str(copy), weight_type=QuantType.QInt8,
                     op_types_to_quantize=["MatMul", "Gemm"], per_channel=True)
    want, got = (ort.InferenceSession(str(f), providers=["CPUExecutionProvider"]).run(None, feeds) for f in (path, copy))
    off = max(float(np.abs(a - b).mean() / max(1e-9, np.abs(a).mean())) for a, b in zip(want, got))
    good = off <= limit
    print(f"{copy.name}: {copy.stat().st_size / 1e6:.1f} MB, {off:.1%} off" + ("" if good else ": too much, not kept"), flush=True)
    if not good:
        copy.unlink()
    return good


# All-In-One looks at five neighbours of each moment, near and far. These do the
# same as its own layers, with the track's length left open.

def _table(x, axis, d):
    import torch
    i = torch.arange(x.shape[axis])
    length = torch._shape_as_tensor(x)[axis]
    c = torch.div(i, d, rounding_mode="floor")
    r = i - c * d
    most = torch.div(length - r + d - 1, d, rounding_mode="floor")
    s = torch.minimum((c - 2).clamp(min=0), most - 5)[:, None] + torch.arange(5)
    return (s * d + r[:, None]).reshape(-1), (s - c[:, None] + 4).reshape(-1)


def _near(k, ix):
    b, h, _, c = k.shape
    return k.index_select(2, ix).reshape(b, h, -1, 5, c)


def _qk1(q, k, _kernel, dilation=1, rpb=None, **_):
    ix, bias = _table(q, 2, dilation)
    return (_near(k, ix) * q[:, :, :, None]).sum(-1) \
        + rpb.index_select(1, bias).reshape(1, rpb.shape[0], -1, 5)


def _av1(a, v, _kernel, dilation=1, **_):
    return (_near(v, _table(v, 2, dilation)[0]) * a[..., None]).sum(3)


def _near2(k, ix):
    b, h, rows, _, c = k.shape
    return k.index_select(3, ix).reshape(b, h, rows, -1, 5, c).permute(0, 1, 3, 2, 4, 5) \
        .reshape(b, h, -1, rows * 5, c)


def _qk2(q, k, _kernel, dilation=1, rpb=None, **_):
    import torch
    ix, bias = _table(q, 3, 1)
    a = torch.matmul(q.permute(0, 1, 3, 2, 4), _near2(k, ix).transpose(-1, -2))
    j = torch.arange(5)
    rows = (j[None] - j[:, None] + 4).reshape(-1)
    b = rpb.index_select(1, rows).index_select(2, bias).reshape(rpb.shape[0], 5, 5, -1, 5) \
        .permute(0, 3, 1, 2, 4).reshape(1, rpb.shape[0], -1, 5, 25)
    return (a + b).permute(0, 1, 3, 2, 4)


def _av2(a, v, _kernel, dilation=1, **_):
    import torch
    return torch.matmul(a.permute(0, 1, 3, 2, 4), _near2(v, _table(v, 3, 1)[0])) \
        .permute(0, 1, 3, 2, 4)


def sections(weights: Path, out: Path) -> None:
    import numpy as np
    import torch
    from allin1_infer.models import dinat
    from allin1_infer.models.allinone import AllInOne
    from omegaconf import OmegaConf
    path = out / "allin1.onnx"
    saved = torch.load(weights, map_location="cpu", weights_only=True)
    cfg = OmegaConf.create(saved["config"])

    class Sections(torch.nn.Module):
        """Takes the spectra of the four stems, so nothing is separated here."""

        def __init__(self):
            super().__init__()
            self.m = AllInOne(cfg)
            self.m.load_state_dict(saved["state_dict"])

        def forward(self, x):
            o = self.m(x)
            return o.logits_section, o.logits_function, o.logits_downbeat

    model, x = Sections().eval(), torch.rand(1, 4, 12001, 81)
    other = torch.rand(1, 4, 15013, 81)
    with torch.no_grad():
        want, want2 = model(x), [w.numpy() for w in model(other)]
    if want[1].shape[1] != 10:
        sys.exit(f"allin1: {want[1].shape[1]} labels instead of the ten the app knows")
    for m in model.modules():
        if isinstance(m, dinat.NeighborhoodAttention1d):
            m.na_qk, m.nattendav = _qk1, _av1
        elif isinstance(m, dinat.NeighborhoodAttention2d):
            m.na_qk, m.nattendav = _qk2, _av2
    with torch.no_grad():
        if max(float((a - b).abs().max()) for a, b in zip(want, model(x))) > 1e-3:
            sys.exit(f"{path.name}: the rewritten layers don't match All-In-One")
    export(model, (x,), path, ["spec"], ["section", "function", "downbeat"],
           ({2: torch.export.Dim("T", min=10240, max=130000)},))
    import onnxruntime as ort
    got = ort.InferenceSession(str(path)).run(None, {"spec": other.numpy()})
    if max(float(abs(a - b).max()) for a, b in zip(got, want2)) > 1e-3:
        sys.exit(f"{path.name} is wrong for tracks of another length")
    small(path, {"spec": np.random.default_rng(1).random((1, 4, 12001, 81), np.float32)}, 0.05)


def filters(path: Path) -> None:
    """The two filter banks that turn spectra into what the models expect."""
    import numpy as np
    from allin1_infer.spectrogram import build_spec_processor
    from beat_this.preprocessing import LogMelSpect
    from madmom_infer.audio.signal import Signal
    log = build_spec_processor()(Signal(np.zeros(44100, np.int16), sample_rate=44100))
    np.savez(path, mel=LogMelSpect().spect_class.mel_scale.fb.numpy().astype(np.float32),
             log=np.asarray(log.filterbank).astype(np.float32))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out", type=Path, nargs="?", default=ROOT / "models")
    ap.add_argument("--weights", type=Path, default=Path("build/weights"))
    ap.add_argument("--one", help=argparse.SUPPRESS)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    a.weights.mkdir(parents=True, exist_ok=True)
    if a.one:
        w = fetch(a.one, a.weights)
        if a.one == "htdemucs":
            stems(w, a.out)
        elif a.one == "beat_this":
            beats(w, a.out)
            filters(a.out / "filters.npz")
        else:
            sections(w, a.out)
        return
    for name in SOURCES:  # one process each: memory is given back in between
        done = {"htdemucs": "htdemucs.onnx", "beat_this": "filters.npz", "allin1": "allin1.onnx"}[name]
        if not (a.out / done).is_file():
            subprocess.check_call([sys.executable, __file__, str(a.out), "--weights",
                                   str(a.weights), "--one", name])
    print(f"Models ready in {a.out}")


if __name__ == "__main__":
    main()
