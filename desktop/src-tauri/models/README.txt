The listening models of CrateMate's Auto-Cue.

  htdemucs.onnx     separates drums, bass, vocals and the rest   (Demucs, MIT)
  beat_this.onnx    finds beats and downbeats                    (Beat This!, MIT)
  allin1.onnx       finds where song sections start, and names   (All-In-One, MIT)
  *.int8.onnx       the same models, quicker on a processor
  filters.npz       filter banks these models listen through

They are made by packaging/export_onnx.py from the original weights and are
not stored in the repository.
