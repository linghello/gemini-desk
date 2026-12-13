"""Optional offline Whisper Base. Only raw mono PCM on stdin, no input paths, no network."""
from pathlib import Path
import hashlib,json,sys
import numpy as np

def main():
    # Verify the existing OpenAI checkpoint before passing it to PyTorch. Never download a model.
    file=Path.home()/".cache/whisper/base.pt"
    if file.is_symlink() or file.resolve()!=file:raise RuntimeError
    with file.open("rb") as f:
        if hashlib.file_digest(f,"sha256").hexdigest()!="ed3a0b6b1c0edf879ad9b11b1af5a0e6ab5db9205f891f668f8b0e6c6326e34e":raise RuntimeError
    raw=sys.stdin.buffer.read(120*32000+1)
    if not 0<len(raw)<=120*32000:raise ValueError
    samples=np.frombuffer(raw,dtype="<i2").astype(np.float32)/32768
    if np.max(np.abs(samples))<.002:
        result={"language":None,"segments":[]}
    else:
        import torch,whisper
        torch.set_num_threads(3)
        torch.set_num_interop_threads(1)
        model=whisper.load_model(str(file),device="cpu")
        data=model.transcribe(samples,fp16=False,verbose=None,temperature=0,condition_on_previous_text=False)
        result={"language":data["language"],"segments":[]}
        for seg in data["segments"][:140]:
            text=seg["text"].strip()
            if not text or seg.get("no_speech_prob",0)>.7 or seg.get("avg_logprob",0)<-1.2:continue
            result["segments"].append(dict(start=seg["start"],end=min(seg["end"],len(samples)/16000),text=text[:320]))
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False).encode("utf-8"))
if __name__=="__main__":main()
