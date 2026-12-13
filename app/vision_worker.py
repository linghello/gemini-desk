"""One short-lived CPU-only Florence-2 session. Input images arrive on stdin, never via paths."""
from pathlib import Path
import sys,os,io,json,base64
ROOT=Path(__file__).resolve().parent/"vision"
MODEL=ROOT/"model"
sys.path.insert(0,str(ROOT/"packages"))
os.environ.update({"OMP_NUM_THREADS":"2","OPENBLAS_NUM_THREADS":"1","TOKENIZERS_PARALLELISM":"false"})
from PIL import Image
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

class Captioner:
    def __init__(self):
        options=ort.SessionOptions()
        options.log_severity_level=3
        options.intra_op_num_threads=3
        options.inter_op_num_threads=1
        options.add_session_config_entry("session.intra_op.allow_spinning","0")
        options.add_session_config_entry("session.inter_op.allow_spinning","0")
        options.enable_cpu_mem_arena=False
        options.enable_mem_pattern=False
        def session(prefix):
            return ort.InferenceSession(str(MODEL/(prefix+"_quantized.onnx")),
                sess_options=options,providers=["CPUExecutionProvider"])
        self.embed=session("embed_tokens")
        self.vision=session("vision_encoder")
        self.encoder=session("encoder_model")
        self.decoder=session("decoder_model_merged")
        self.decoder_keys=[i.name for i in self.decoder.get_inputs() if i.name.startswith("past_key_values.")]
        self.out_keys=[v.name.replace("present.","past_key_values.") for v in self.decoder.get_outputs()[1:]]
        self.config=json.loads((MODEL/"preprocessor_config.json").read_text(encoding="utf8"))
        self.tokenizer=Tokenizer.from_file(str(MODEL/"tokenizer.json"))
        self.mean=np.array(self.config["image_mean"],dtype=np.float32)
        self.std=np.array(self.config["image_std"],dtype=np.float32)
    def embedding(self,tokens):
        return self.embed.run(None,{"input_ids":np.array([tokens],dtype=np.int64)})[0]
    def features(self,image):
        size=self.config["size"]
        image=image.convert("RGB").resize((size["width"],size["height"]),Image.Resampling.BICUBIC)
        pixels=(np.asarray(image,dtype=np.float32)/255.-self.mean)/self.std
        values=np.ascontiguousarray(pixels.transpose(2,0,1)[None])
        return self.vision.run(None,{"pixel_values":values})[0]
    def describe(self,features,task="<CAPTION>",max_tokens=38):
        prompt=self.config["task_prompts_without_inputs"][task]
        tokens=self.tokenizer.encode(prompt).ids
        inputs=np.concatenate([features,self.embedding(tokens)],axis=1)
        mask=np.ones(inputs.shape[:2],dtype=np.int64)
        state=self.encoder.run(None,{"inputs_embeds":inputs,"attention_mask":mask})[0]
        empty=np.empty((1,12,0,64),dtype=np.float32)
        feed={key:empty for key in self.decoder_keys}
        feed.update(encoder_attention_mask=mask,encoder_hidden_states=state)
        tokens=[2]
        for n in range(max_tokens):
            feed.update(inputs_embeds=self.embedding(tokens[-1:]),use_cache_branch=np.array([n>0],dtype=np.bool_))
            outputs=self.decoder.run(None,feed)
            logits=outputs[0][0,-1]
            if not np.isfinite(logits).all():return ""
            if n>=4:
                # Block repeated trigrams on short visual descriptions.
                for i in range(len(tokens)-2):
                    if tokens[i:i+2]==tokens[-2:]:logits[tokens[i+2]]=-np.inf
            chosen=int(np.argmax(logits))
            if chosen==2:break
            tokens.append(chosen)
            for k,value in zip(self.out_keys,outputs[1:]):
                if n and ".encoder." in k:continue
                feed[k]=value
        return self.tokenizer.decode(tokens,skip_special_tokens=True).strip()[:420]
def main():
    raw=json.loads(sys.stdin.buffer.read(16*1024*1024))
    if not isinstance(raw,list) or not 1<=len(raw)<=5:raise ValueError
    model=Captioner()
    out=[]
    for encoded in raw:
        with Image.open(io.BytesIO(base64.b64decode(encoded,validate=True)),formats=["JPEG","PNG"]) as im:
            if im.width*im.height>3000000:raise ValueError
            features=model.features(im)
        task="<DETAILED_CAPTION>" if len(raw)==1 else "<CAPTION>"
        out.append(model.describe(features,task,60 if len(raw)==1 else 36))
    sys.stdout.buffer.write(json.dumps(out,ensure_ascii=False).encode("utf-8"))

if __name__=="__main__":main()
