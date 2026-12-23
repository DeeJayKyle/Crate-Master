The listening models of CrateMate's Auto-Cue.

  htdemucs.onnx     separates drums, bass, vocals and the rest   (Demucs, MIT)
  beat_this.onnx    finds beats and downbeats                    (Beat This!, MIT)
  sections-*.onnx   find where song sections start               (All-In-One, MIT)
  filters.npz       filter banks these models listen through

They are made by packaging/export_models.py from the original weights and are
not stored in the repository.
