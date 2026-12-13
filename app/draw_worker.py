"""No file, process, network, or Python bindings are exposed to the JS context."""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/'renderer/packages'))
import quickjs

def main():
    ctx=quickjs.Context()
    ctx.set_memory_limit(16*1024*1024)
    ctx.set_time_limit(.08)
    ctx.set_max_stack_size(384*1024)
    code=json.loads(sys.stdin.buffer.readline(160000))
    if not isinstance(code,str) or len(code)>20000:raise ValueError
    # Only strings cross this boundary. No add_callable, dynamic module loader or std/os library.
    ctx.eval('"use strict";const draw=('+code+'\n);if(typeof draw!=="function")throw Error("frame");')
    for raw in sys.stdin.buffer:
        if len(raw)>8000:break
        ctx.set_time_limit(.04)
        data=ctx.eval('"use strict";JSON.stringify(draw('+json.dumps(json.loads(raw),allow_nan=False)+'))')
        if not isinstance(data,str) or len(data)>24000:break
        out=data.encode("utf8")
        if b'\n' in out or len(out)>48000:break
        sys.stdout.buffer.write(out+b'\n')
        sys.stdout.buffer.flush()

if __name__=="__main__":main()
