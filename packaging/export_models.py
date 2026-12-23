#!/usr/bin/env python3
"""Make the listening models CrateMate ships: python packaging/export_models.py OUT_DIR

Downloads the original weights, checks them, converts them to ONNX and compares
every converted model with the original. Needs packaging/requirements-models.txt;
the app itself needs only onnxruntime.

  htdemucs     MIT      github.com/adefossez/demucs
  Beat This!   MIT      github.com/CPJKU/beat_this
  All-In-One   MIT      github.com/mir-aidj/all-in-one
"""

import argparse
import hashlib
import subprocess
import sys
import urllib.request
from pathlib import Path

HF = "https://huggingface.co/taejunkim/allinone/resolve/main/"
SOURCES = {
    "htdemucs": ("https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th",
                 "8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4"),
    "beat_this": ("https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt",
                  "8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331"),
    "sections-0": (HF + "all-fold0-40pa2vpn.pth",
                   "c5efdcf2cf48dbfd68611b840b5f644fa67d819e24bc7d459113a89ebd3e5587"),
    "sections-1": (HF + "all-fold1-ixhnrlbv.pth",
                   "570108dc6ffb851328d4105abd52b1204a97797173e4210191c41ad71adb22c5"),
    "sections-2": (HF + "all-fold2-b9yx1jtt.pth",
                   "77865ffdb3d549f55e050c17fbea654fc40180bb9385b78fc1bc345f9700cff5"),
    "sections-3": (HF + "all-fold3-ri1y9ns9.pth",
                   "5cfb741e884f20518c2d4644bcfdca320af6d2e3d3692d9616e58a889de5b549"),
    "sections-4": (HF + "all-fold4-u6l5vhox.pth",
                   "03a2c30fd28a646d995dac594cd53fb9a372c907a9c9d0f15f52480bf9d7539f"),
    "sections-5": (HF + "all-fold5-m7dx7spr.pth",
                   "d95bafbbbf55f6094fa1a00a51b8bffc07fdd25c4b14bf2270407bc925562896"),
    "sections-6": (HF + "all-fold6-4j7nqihf.pth",
                   "dc40cd1dae1ce1a9ebe9c9a6a172cdc1bf5969b5bd0418e800af6d14b2536b51"),
    "sections-7": (HF + "all-fold7-f0qjbkoz.pth",
                   "52d540b19f0be6a6b06840d831f63bdcb901e1e372ca20356144d9f32f3b48b2"),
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


def beats(weights: Path, out: Path) -> None:
    import torch
    from beat_this.inference import load_model

    class Beats(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.m = load_model(str(weights), "cpu")

        def forward(self, x):
            o = self.m(x)
            return o["beat"], o["downbeat"]

    export(Beats(), (torch.randn(1, 1500, 128),), out / "beat_this.onnx", ["spec"],
           ["beat", "downbeat"])
    # For processors: weights as 8-bit numbers. 1.6 times as fast, and right on as many
    # of 45 songs whose bars were marked by people.
    from onnxruntime.quantization import QuantType, quantize_dynamic
    small = out / "beat_this.int8.onnx"
    quantize_dynamic(str(out / "beat_this.onnx"), str(small), weight_type=QuantType.QInt8,
                     op_types_to_quantize=["MatMul", "Gemm"], per_channel=True)
    import numpy as np
    import onnxruntime as ort
    x = np.random.default_rng(1).random((1, 1500, 128), np.float32) * 3
    a, b = (ort.InferenceSession(str(f)).run(None, {"spec": x})[0] for f in (out / "beat_this.onnx", small))
    if float(abs(a - b).mean()) > 0.05 * float(abs(a).mean()):
        sys.exit("the 8-bit beat model differs too much from the original")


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


def sections(weights: Path, path: Path) -> None:
    import torch
    from allin1_infer.models import dinat
    from allin1_infer.models.allinone import AllInOne, Head
    from omegaconf import OmegaConf
    saved = torch.load(weights, map_location="cpu", weights_only=False)
    cfg = OmegaConf.create(saved["config"])
    cfg.data.num_labels = 10
    state = saved["state_dict"]

    class TwoHeads(torch.nn.Module):
        def __init__(self):
            super().__init__()
            club = OmegaConf.create(OmegaConf.to_container(cfg))
            club.data.num_labels = 11
            self.harmonix = Head(num_classes=10, cfg=cfg)
            self.raveform = Head(num_classes=11, cfg=club)

        def forward(self, x):
            return torch.cat([self.harmonix(x), self.raveform(x)], 1)

    class Sections(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.kind = torch.nn.Linear(96, 2)
            self.kind.load_state_dict({k.split(".")[1]: state.pop(k) for k in list(state)
                                       if k.startswith("dataset_classifier")})
            self.m = AllInOne(cfg)
            self.m.function_classifier = TwoHeads()
            self.m.load_state_dict(state)

        def forward(self, x):
            o = self.m(x)
            e = o.embeddings.permute(0, 2, 1, 3).flatten(2)
            return o.logits_section, o.logits_function, o.logits_downbeat, self.kind(e.mean(1))

    model, x = Sections().eval(), torch.rand(1, 4, 12001, 81)
    other = torch.rand(1, 4, 15013, 81)
    with torch.no_grad():
        want, want2 = model(x), [w.numpy() for w in model(other)]
    for m in model.modules():
        if isinstance(m, dinat.NeighborhoodAttention1d):
            m.na_qk, m.nattendav = _qk1, _av1
        elif isinstance(m, dinat.NeighborhoodAttention2d):
            m.na_qk, m.nattendav = _qk2, _av2
    with torch.no_grad():
        if max(float((a - b).abs().max()) for a, b in zip(want, model(x))) > 1e-3:
            sys.exit(f"{path.name}: the rewritten layers don't match All-In-One")
    export(model, (x,), path, ["spec"], ["section", "function", "downbeat", "kind"],
           ({2: torch.export.Dim("T", min=10240, max=130000)},))
    import onnxruntime as ort
    got = ort.InferenceSession(str(path)).run(None, {"spec": other.numpy()})
    if max(float(abs(a - b).max()) for a, b in zip(got, want2)) > 1e-3:
        sys.exit(f"{path.name} is wrong for tracks of another length")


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
    ap.add_argument("out", type=Path)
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
            sections(w, a.out / f"{a.one}.onnx")
        return
    for name in SOURCES:  # one process each: memory is given back in between
        done = {"htdemucs": "htdemucs.onnx", "beat_this": "filters.npz"}.get(name, f"{name}.onnx")
        if not (a.out / done).is_file():
            subprocess.check_call([sys.executable, __file__, str(a.out), "--weights",
                                   str(a.weights), "--one", name])
    print(f"Models ready in {a.out}")


if __name__ == "__main__":
    main()
